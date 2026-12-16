"""Organisations-Endpoints: CRUD und Mitgliederverwaltung.

Refaktoriert auf das neue Rollensystem (April 2026).
Permission-Checks laufen über `require()` aus app.core.permissions.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.config import settings
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import (
    GlobalRole, PermissionSet, require, require_membership, write_audit,
    SYSTEM_ROLE_OWNER, SYSTEM_ROLE_MEMBER,
)
from app.models.base import get_db
from app.models.organization import OrgMembership, Organization
from app.models.org_invite import OrgInvite
from app.models.org_role import OrgRole
from app.models.user import User
from app.schemas.organization import (
    OrgCreate, OrgMemberAdd, OrgResponse, OrgUpdate,
)
from app.services.role_service import RoleService

router = APIRouter(prefix="/api/orgs", tags=["Organisationen"])


# ============ Anti-Eskalation (S1/S2, 2026-07-25) ============
#
# `role.assign` und `member.invite` waren reine Ja/Nein-Rechte: wer sie hatte,
# durfte *jede* Rolle der Org vergeben — auch die Owner-Rolle. Ein Co-Admin
# (rank 70) konnte sich damit selbst zum Owner (rank 100, Permissions `*`)
# machen bzw. einen Zweitaccount als Owner einladen. Dieselbe Schranke gibt es
# in der Discord-Mapping-API seit jeher (api/discord.py::put_mappings) — die
# beiden Wege hier waren schlicht übersehen worden.
#
# Regel:
#   * Super-Admin  → darf alles (globaler Bypass, role_rank 999).
#   * Org-Owner    → darf alles in der eigenen Org, inkl. weiterer Owner.
#   * alle anderen → nur Rollen **strikt unterhalb** des eigenen Rangs, und
#                    nur bei Mitgliedern, die selbst strikt darunter liegen.
#
# Der zweite Teil ist wichtig: ohne ihn könnte ein Co-Admin zwar keinen Owner
# erzeugen, aber einen bestehenden Admin (rank 80) auf „Gast" herabstufen.


def _may_manage_rank(perms: PermissionSet) -> bool:
    """True, wenn der Aufrufer die Rangschranke gar nicht braucht."""
    return perms.is_super_admin or perms.is_owner


def _assert_rank_below(perms: PermissionSet, role: OrgRole, what: str) -> None:
    """Wirft, wenn `role` nicht strikt unter dem Rang des Aufrufers liegt."""
    if _may_manage_rank(perms):
        return
    if role.rank >= perms.role_rank:
        raise PermissionDeniedError(
            f"{what}: Die Rolle '{role.name}' ist mindestens so hoch wie deine "
            "eigene Rolle"
        )


async def _load_org_role(db: AsyncSession, org_id: int, role_id: int) -> OrgRole:
    """Rolle laden und dabei die Org-Zugehörigkeit erzwingen.

    `RoleService.get_role` prüft die `org_id` **nicht** — für eine
    Sicherheitsentscheidung ist das zu wenig, sonst liesse sich der Rang einer
    gleichnamigen Rolle aus einer fremden Org als Vergleichswert unterschieben.
    """
    role = (
        await db.execute(
            select(OrgRole).where(OrgRole.id == role_id, OrgRole.org_id == org_id)
        )
    ).scalar_one_or_none()
    if role is None:
        raise NotFoundError("Org-Rolle", role_id)
    return role


# ============ List / Create ============

@router.get("", response_model=list[OrgResponse])
async def list_orgs(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Organization]:
    if user.global_role == GlobalRole.SUPER_ADMIN.value:
        result = await db.execute(select(Organization))
        return list(result.scalars().all())
    result = await db.execute(
        select(Organization).join(OrgMembership)
        .where(OrgMembership.user_id == user.id)
    )
    return list(result.scalars().all())


@router.post("", response_model=OrgResponse, status_code=201)
async def create_org(
    data: OrgCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Organization:
    """Neue Organisation erstellen. Default-Rollen werden automatisch angelegt,
    Ersteller (oder explizit gewählter Owner) wird Owner."""
    existing = await db.execute(
        select(Organization).where(
            (Organization.name == data.name) | (Organization.slug == data.slug)
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("Organisationsname oder Slug bereits vergeben")

    org_data = data.model_dump(exclude={"owner_id"})
    # H7 (Massenzuweisung): Ressourcen-Limits und der Billing-Schalter sind eine
    # Betreiber-Entscheidung. `update_org` schützt sie bereits super-admin-only —
    # bei der Erstellung fehlte die Prüfung, sodass sich jeder Nutzer eine Org
    # mit beliebig hohen Limits anlegen konnte. Nicht-privilegierte Ersteller
    # bekommen daher immer die Standardwerte des Schemas.
    if user.global_role not in (GlobalRole.SUPER_ADMIN.value, GlobalRole.SUPER_MOD.value):
        for _f in ("max_cpu_cores", "max_ram_mb", "max_containers",
                   "max_backup_gb_per_container", "billing_enabled"):
            org_data[_f] = OrgCreate.model_fields[_f].default
        # Orgs pro Nutzer begrenzen — sonst vervielfacht jede neue Org das Kontingent.
        if settings.max_orgs_per_user:
            owned = (
                await db.execute(
                    select(func.count()).select_from(OrgMembership).join(OrgRole, OrgMembership.role_id == OrgRole.id)
                    .where(OrgMembership.user_id == user.id, OrgRole.slug == SYSTEM_ROLE_OWNER)
                )
            ).scalar_one()
            if owned >= settings.max_orgs_per_user:
                raise AppError(
                    "ORG_LIMIT",
                    f"Du kannst höchstens {settings.max_orgs_per_user} Organisationen anlegen",
                    403,
                )
    org = Organization(**org_data)
    db.add(org)
    await db.flush()

    # Default-Rollen anlegen
    service = RoleService(db)
    await service.ensure_default_roles(org.id)

    # Multi-Node: neue Org darf zunächst die Standard-Region nutzen; weitere
    # Regionen gibt der Super-Admin frei.
    from app.services.nodes import grant_default_region
    await grant_default_region(db, org.id)

    # Owner bestimmen
    owner_user_id = user.id
    if data.owner_id and user.global_role == GlobalRole.SUPER_ADMIN.value:
        owner_user = (await db.execute(select(User).where(User.id == data.owner_id))).scalar_one_or_none()
        if owner_user is not None:
            owner_user_id = data.owner_id

    owner_role = await service.get_role_by_slug(org.id, SYSTEM_ROLE_OWNER)
    # Owner-Membership nur anlegen, wenn der Ziel-Owner KEIN Super-Admin ist.
    # Super-Admins haben keine Memberships (Zugriff via global_role-Bypass).
    owner_user = (await db.execute(select(User).where(User.id == owner_user_id))).scalar_one_or_none()
    if owner_user is not None and owner_user.global_role != GlobalRole.SUPER_ADMIN.value:
        db.add(OrgMembership(user_id=owner_user_id, org_id=org.id, role_id=owner_role.id))

    await db.flush()
    await db.refresh(org)

    await log_activity(
        db=db, user_id=user.id, action='org.create',
        target_type='org', target_id=org.id, target_name=org.name,
        details={'created_by': user.username},
    )
    return org


# ============ Read / Update / Delete ============

@router.get("/{org_id}", response_model=OrgResponse)
async def get_org(
    org_id: int,
    perms: PermissionSet = Depends(require_membership()),
    db: AsyncSession = Depends(get_db),
) -> Organization:
    org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)
    return org


@router.put("/{org_id}", response_model=OrgResponse)
async def update_org(
    org_id: int,
    data: OrgUpdate,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("org.settings")),
    db: AsyncSession = Depends(get_db),
) -> Organization:
    """Org-Settings ändern. Ressourcen-Limits nur für Super Admin / Super Mod."""
    org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)

    limit_fields = {
        "max_cpu_cores", "max_ram_mb", "max_containers",
        "max_backup_gb_per_container",
        # Ob eine Org abgerechnet wird bzw. ihre Abrechnung sieht, ist eine
        # Betreiber-Entscheidung — nicht die der Org selbst.
        "billing_enabled",
    }
    updates = data.model_dump(exclude_unset=True)
    for field in limit_fields:
        if field in updates and user.global_role not in (GlobalRole.SUPER_ADMIN.value, GlobalRole.SUPER_MOD.value):
            raise PermissionDeniedError(
                "Ressourcen-Limits und der Billing-Schalter dürfen nur von Super Admin/Mod geändert werden"
            )

    changes = {k: v for k, v in updates.items() if k not in limit_fields}
    for field in limit_fields:
        if field in updates:
            changes[field] = f"{getattr(org, field)} → {updates[field]}"
    for field, value in updates.items():
        setattr(org, field, value)

    await db.flush()
    await db.refresh(org)
    if changes:
        await log_activity(
            db=db, user_id=user.id, action='org.update',
            target_type='org', target_id=org_id, target_name=org.name,
            details=changes,
        )
    return org


@router.delete("/{org_id}", status_code=204)
async def delete_org(
    org_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Org löschen — nur Super Admin."""
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super Admins dürfen Organisationen löschen")

    org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)
    org_name = org.name
    await db.delete(org)
    await db.flush()
    await log_activity(
        db=db, user_id=user.id, action='org.delete',
        target_type='org', target_id=org_id, target_name=org_name,
        details={'deleted_by': user.username},
    )


# ============ Members ============

@router.get("/{org_id}/members")
async def list_members(
    org_id: int,
    perms: PermissionSet = Depends(require("member.view")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    result = await db.execute(
        select(OrgMembership, User.username, User.email, OrgRole.slug, OrgRole.name)
        .join(User, OrgMembership.user_id == User.id)
        .join(OrgRole, OrgMembership.role_id == OrgRole.id)
        .where(OrgMembership.org_id == org_id)
    )
    members = []
    for m, username, email, slug, role_name in result.all():
        members.append({
            "id": m.id,
            "user_id": m.user_id,
            "org_id": m.org_id,
            "role_id": m.role_id,
            "role_slug": slug,
            "role_name": role_name,
            "role": slug if slug in ("owner", "admin", "member") else "member",  # Legacy-Compat
            "is_owner": slug == SYSTEM_ROLE_OWNER,
            "joined_at": m.joined_at.isoformat(),
            "username": username,
            "email": email,
        })
    return members


@router.post("/{org_id}/members", status_code=201)
async def add_member(
    org_id: int,
    data: OrgMemberAdd,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("member.invite")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Einladung an User senden.

    S2 (2026-07-25): `data.role` (ein Rollen-Slug) wurde bisher ungeprüft in
    den Invite geschrieben. `accept_invite` löst ihn später auf und legt die
    Membership an — wer `member.invite` hatte, konnte damit einen
    Zweitaccount als `owner` einladen und sich so die Org übernehmen. Jetzt
    wird der Slug gegen die Rollen **dieser** Org aufgelöst und derselben
    Rangschranke unterworfen wie die direkte Rollenzuweisung (S1).
    """
    service = RoleService(db)
    invite_role = await service.get_role_by_slug(org_id, data.role)
    if invite_role is None:
        # Vorher lief ein unbekannter Slug still in den `member`-Fallback in
        # accept_invite. Ein Tippfehler soll auffallen, nicht stillschweigend
        # eine andere Rolle vergeben.
        raise NotFoundError("Org-Rolle", data.role)
    _assert_rank_below(perms, invite_role, "Rolle nicht einladbar")

    # Die Antwort verrät nicht, ob es das Konto gibt: unbekannter Name, offene
    # Einladung und neue Einladung sehen gleich aus. Nur „schon Mitglied" ist
    # ein 409 — Mitglieder sieht der Einladende ohnehin in der Liste.
    generic = {"status": "pending", "detail": "Falls ein passendes Konto existiert, wurde eine Einladung angelegt"}
    if not data.username and not data.email:
        raise AppError("VALIDATION_ERROR", "Benutzername oder E-Mail-Adresse angeben", 422)
    if data.username:
        cond = User.username == data.username.strip()
    else:
        cond = func.lower(User.email) == data.email.strip().lower()
    target_user = (await db.execute(select(User).where(cond))).scalar_one_or_none()
    if target_user is None or not target_user.is_active:
        return generic

    existing = await db.execute(
        select(OrgMembership).where(
            OrgMembership.user_id == target_user.id,
            OrgMembership.org_id == org_id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("Benutzer ist bereits Mitglied")

    pending = await db.execute(
        select(OrgInvite).where(
            OrgInvite.user_id == target_user.id,
            OrgInvite.org_id == org_id,
            OrgInvite.status == "pending",
        )
    )
    if pending.scalar_one_or_none() is not None:
        return generic

    invite = OrgInvite(
        user_id=target_user.id, org_id=org_id, role=data.role,
        status="pending", invited_by=user.id,
    )
    db.add(invite)
    await db.flush()
    await db.refresh(invite)

    org_obj = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    org_name = org_obj.name if org_obj else f"Org #{org_id}"
    await log_activity(
        db=db, user_id=user.id, action='member.add',
        target_type='member', target_id=invite.id,
        target_name=target_user.username,
        details={'org_id': org_id, 'org_name': org_name, 'role': data.role, 'invited_by': user.username},
    )
    return generic


@router.delete("/{org_id}/members/{member_id}", status_code=204)
async def remove_member(
    org_id: int,
    member_id: int,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("member.remove")),
    db: AsyncSession = Depends(get_db),
) -> None:
    target = (await db.execute(
        select(OrgMembership).where(OrgMembership.id == member_id, OrgMembership.org_id == org_id)
    )).scalar_one_or_none()
    if target is None:
        raise NotFoundError("Mitgliedschaft", member_id)

    target_role = (await db.execute(select(OrgRole).where(OrgRole.id == target.role_id))).scalar_one_or_none()
    if target_role and target_role.slug == SYSTEM_ROLE_OWNER:
        raise PermissionDeniedError("Der Owner kann nicht entfernt werden")

    # S11: gleiche Rangschranke wie bei S1. Der Owner-Schutz oben allein reichte
    # nicht — ein Co-Admin (rank 70) konnte damit zwar keinen Owner, aber jeden
    # Admin (rank 80) aus der Org werfen.
    if target_role is not None:
        _assert_rank_below(perms, target_role, "Mitglied nicht entfernbar")

    target_user = (await db.execute(select(User).where(User.id == target.user_id))).scalar_one_or_none()
    username = target_user.username if target_user else f"User #{target.user_id}"

    await db.delete(target)
    await db.flush()
    await log_activity(
        db=db, user_id=user.id, action='member.remove',
        target_type='member', target_id=member_id, target_name=username,
        details={'org_id': org_id, 'removed_by': user.username},
    )


@router.put("/{org_id}/members/{member_id}/role")
async def update_member_role(
    org_id: int,
    member_id: int,
    data: dict,  # {"role_id": int}
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.assign")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    role_id = data.get("role_id")
    if not role_id:
        raise PermissionDeniedError("role_id ist erforderlich")

    service = RoleService(db)

    # S1: Anti-Eskalation. Ohne diese beiden Prüfungen reichte `role.assign`,
    # um sich selbst die Owner-Rolle zu geben oder Höherrangige zu degradieren.
    new_role = await _load_org_role(db, org_id, role_id)
    _assert_rank_below(perms, new_role, "Rolle nicht zuweisbar")

    current = (
        await db.execute(
            select(OrgMembership).where(
                OrgMembership.id == member_id, OrgMembership.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if current is None:
        raise NotFoundError("Mitgliedschaft", member_id)
    current_role = await _load_org_role(db, org_id, current.role_id)
    _assert_rank_below(perms, current_role, "Mitglied nicht änderbar")

    target = await service.assign_role_to_member(org_id, member_id, role_id)

    await write_audit(
        db, org_id=org_id, actor_user=user, action="role_assigned",
        target_user_id=target.user_id, target_role_id=role_id,
        details={"membership_id": member_id},
        impersonating=perms.impersonating,
    )
    await log_activity(
        db=db, user_id=user.id, action='member.role.update',
        target_type='member', target_id=member_id, target_name=str(target.user_id),
        details={'org_id': org_id, 'role_id': role_id, 'updated_by': user.username},
    )
    role_slug = (await service.get_role(role_id)).slug
    return {
        "id": target.id, "user_id": target.user_id, "org_id": target.org_id,
        "role_id": target.role_id, "role_slug": role_slug,
        "is_owner": role_slug == SYSTEM_ROLE_OWNER,
    }


@router.put("/{org_id}/owner")
async def transfer_ownership(
    org_id: int,
    data: dict,  # {"new_owner_user_id": int}
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Ownership übertragen.

    - Aktueller Owner darf transferieren.
    - Super Admin darf jede Org übernehmen, auch ohne Mitgliedschaft (für leere Orgs).
    """
    new_owner_user_id = data.get("new_owner_user_id")
    if not new_owner_user_id:
        raise PermissionDeniedError("new_owner_user_id ist erforderlich")

    is_super_admin = user.global_role == GlobalRole.SUPER_ADMIN.value
    service = RoleService(db)
    owner_role = await service.get_role_by_slug(org_id, SYSTEM_ROLE_OWNER)
    member_role = await service.get_role_by_slug(org_id, SYSTEM_ROLE_MEMBER)
    if owner_role is None:
        raise NotFoundError("Owner-Rolle", org_id)

    # Aufrufer-Membership
    current = (await db.execute(
        select(OrgMembership).where(
            OrgMembership.user_id == user.id, OrgMembership.org_id == org_id,
        )
    )).scalar_one_or_none()

    if not is_super_admin:
        if current is None or current.role_id != owner_role.id:
            raise PermissionDeniedError("Nur der aktuelle Owner kann Ownership übertragen")

    # Ziel-User
    new_owner_user = (await db.execute(select(User).where(User.id == new_owner_user_id))).scalar_one_or_none()
    if new_owner_user is None:
        raise NotFoundError("Benutzer", new_owner_user_id)

    new_owner = (await db.execute(
        select(OrgMembership).where(
            OrgMembership.user_id == new_owner_user_id, OrgMembership.org_id == org_id,
        )
    )).scalar_one_or_none()

    if new_owner is None:
        if not is_super_admin:
            raise PermissionDeniedError("Ziel-User ist kein Mitglied")
        new_owner = OrgMembership(
            user_id=new_owner_user_id, org_id=org_id, role_id=owner_role.id,
        )
        db.add(new_owner)
    else:
        new_owner.role_id = owner_role.id

    # Alter Owner wird Member (außer es war ein Super-Admin der nicht mehr in der Org sein soll)
    if current is not None and current.user_id != new_owner_user_id and current.role_id == owner_role.id:
        current.role_id = member_role.id if member_role else current.role_id

    await db.flush()
    await db.refresh(new_owner)

    await write_audit(
        db, org_id=org_id, actor_user=user, action="ownership_transferred",
        target_user_id=new_owner_user_id, target_role_id=owner_role.id,
        details={"old_owner_user_id": current.user_id if current else None},
    )
    await log_activity(
        db=db, user_id=user.id, action='org.owner.transfer',
        target_type='org', target_id=org_id, target_name=f"Org #{org_id}",
        details={
            'old_owner_id': current.user_id if current else None,
            'new_owner_id': new_owner_user_id,
            'is_super_admin_action': is_super_admin,
        },
    )
    return {
        "success": True,
        "old_owner": {"user_id": current.user_id} if current else None,
        "new_owner": {"user_id": new_owner_user_id, "role_id": new_owner.role_id},
    }


# ============ /me ============

@router.get("/{org_id}/me")
async def get_my_membership(
    org_id: int,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require_membership()),
) -> dict:
    """Eigene Mitgliedschaft + Permissions abrufen (Frontend nutzt das für UI-Gating)."""
    return {
        "user_id": user.id,
        "org_id": org_id,
        **perms.to_dict(),
    }


@router.get("/{org_id}/me/permissions")
async def get_my_permissions(
    org_id: int,
    perms: PermissionSet = Depends(require_membership()),
) -> dict:
    return perms.to_dict()
