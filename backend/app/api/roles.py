"""API-Endpoints für Org-Rollen-Verwaltung (neues System)."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.errors import NotFoundError
from app.core.permissions import (
    AVAILABLE_PERMISSIONS, PermissionSet, require, require_membership,
    write_audit, all_default_roles, TEMPLATE_ROLES,
    assert_role_manageable, validate_grantable_permissions,
)
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.org_role import OrgRole, OrgRoleKind
from app.models.user import User
from app.schemas.organization import (
    OrgRoleCreate, OrgRoleUpdate, RoleTemplateResponse,
)
from app.services.role_service import RoleService


router_global = APIRouter(prefix="/api/orgs/roles", tags=["Organisationen Rollen Global"])
router_org = APIRouter(prefix="/api/orgs/{org_id}/roles", tags=["Organisationen Rollen"])


# ============ Globale Endpoints ============

@router_global.get("/templates")
async def list_role_templates() -> list[RoleTemplateResponse]:
    """Vordefinierte Rollen-Templates (zum Anzeigen im Rollen-Wizard)."""
    return [
        RoleTemplateResponse(
            name=t.name,
            description=t.description,
            permissions=list(t.permissions),
            color=t.color,
        )
        for t in TEMPLATE_ROLES
    ]


@router_global.get("/permissions")
async def list_available_permissions() -> dict:
    return {
        "permissions": [
            {"id": pid, "label": label} for pid, label in AVAILABLE_PERMISSIONS.items()
        ],
        "categories": {
            "server": "Server-Verwaltung",
            "mod": "Mods/Plugins",
            "player": "Spieler",
            "member": "Mitglieder",
            "role": "Rollen",
            "ticket": "Tickets",
            "billing": "Abrechnung",
            "org": "Organisation",
        },
    }


# ============ Org-spezifische Endpoints ============

def _serialize_role(role: OrgRole, member_count: int) -> dict:
    return {
        "id": role.id,
        "org_id": role.org_id,
        "slug": role.slug,
        "name": role.name,
        "description": role.description,
        "kind": role.kind,
        "rank": role.rank,
        "color": role.color,
        "is_system": role.kind == OrgRoleKind.SYSTEM.value,
        "is_editable": role.kind != OrgRoleKind.SYSTEM.value,
        "created_at": role.created_at.isoformat(),
        "permissions": [{"permission": p.permission} for p in role.permissions],
        "member_count": member_count,
    }


@router_org.get("")
async def list_roles(
    org_id: int,
    perms: PermissionSet = Depends(require("role.view")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    service = RoleService(db)
    roles = await service.get_all_roles(org_id)
    counts = await service.get_role_member_counts([r.id for r in roles])
    return [_serialize_role(r, counts.get(r.id, 0)) for r in roles]


@router_org.post("", status_code=201)
async def create_role(
    org_id: int,
    data: OrgRoleCreate,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.create")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    service = RoleService(db)
    # M3: Nur bekannte Berechtigungen, kein '*', und nichts über die eigenen
    # Rechte hinaus — sonst wäre `role.create` ein Eskalationspfad.
    validate_grantable_permissions(perms, data.permissions)
    # Slug aus Name generieren wenn nicht angegeben
    slug = (data.name or "").lower().replace(" ", "_").replace("-", "_")[:50] or "custom_role"
    role = await service.create_role(
        org_id=org_id, slug=slug, name=data.name,
        permissions=data.permissions, description=data.description,
        color=data.color, rank=30,
    )
    await write_audit(
        db, org_id=org_id, actor_user=user, action="role_created",
        target_role_id=role.id, details={"name": role.name, "permissions": data.permissions},
        impersonating=perms.impersonating,
    )
    role = await service.get_role(role.id)
    return _serialize_role(role, 0)


@router_org.get("/{role_id}")
async def get_role(
    org_id: int,
    role_id: int,
    perms: PermissionSet = Depends(require("role.view")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    service = RoleService(db)
    role = await service.get_role_in_org(org_id, role_id)
    return _serialize_role(role, await service.get_role_member_count(role_id))


@router_org.put("/{role_id}")
async def update_role(
    org_id: int,
    role_id: int,
    data: OrgRoleUpdate,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.edit")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    service = RoleService(db)
    existing = await service.get_role_in_org(org_id, role_id)
    assert_role_manageable(perms, existing, "Rolle nicht änderbar")
    role = await service.update_role(
        org_id=org_id, role_id=role_id, name=data.name,
        description=data.description, color=data.color,
    )
    await write_audit(
        db, org_id=org_id, actor_user=user, action="role_updated",
        target_role_id=role_id, details=data.model_dump(exclude_unset=True),
        impersonating=perms.impersonating,
    )
    role = await service.get_role_in_org(org_id, role_id)
    return _serialize_role(role, await service.get_role_member_count(role_id))


@router_org.put("/{role_id}/permissions")
async def set_role_permissions(
    org_id: int,
    role_id: int,
    permissions: list[str],
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.edit")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    service = RoleService(db)
    # K2/K3/M3: Rolle muss zur Org gehören, strikt unter dem eigenen Rang
    # liegen, und es dürfen nur eigene, bekannte Berechtigungen (kein '*')
    # vergeben werden.
    existing = await service.get_role_in_org(org_id, role_id)
    assert_role_manageable(perms, existing, "Rolle nicht änderbar")
    validate_grantable_permissions(perms, permissions)
    await service.set_permissions(org_id, role_id, permissions)
    await write_audit(
        db, org_id=org_id, actor_user=user, action="permission_changed",
        target_role_id=role_id, details={"permissions": permissions},
        impersonating=perms.impersonating,
    )
    role = await service.get_role_in_org(org_id, role_id)
    return _serialize_role(role, await service.get_role_member_count(role_id))


@router_org.delete("/{role_id}", status_code=204)
async def delete_role(
    org_id: int,
    role_id: int,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.delete")),
    db: AsyncSession = Depends(get_db),
) -> None:
    service = RoleService(db)
    existing = await service.get_role_in_org(org_id, role_id)
    assert_role_manageable(perms, existing, "Rolle nicht löschbar")
    await service.delete_role(org_id, role_id)
    await write_audit(
        db, org_id=org_id, actor_user=user, action="role_deleted",
        target_role_id=role_id, impersonating=perms.impersonating,
    )


@router_org.post("/{role_id}/assign")
async def assign_role(
    org_id: int,
    role_id: int,
    member_id: int,
    user: User = Depends(get_current_user),
    perms: PermissionSet = Depends(require("role.assign")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    service = RoleService(db)
    # K3: Anti-Eskalation. Ohne diese Prüfungen reichte `role.assign`, um sich
    # selbst die Owner-Rolle zu geben oder Höherrangige zu degradieren. Sowohl
    # die Zielrolle als auch die aktuelle Rolle des Mitglieds müssen strikt
    # unter dem eigenen Rang liegen (Owner/Super-Admin ausgenommen).
    new_role = await service.get_role_in_org(org_id, role_id)
    assert_role_manageable(perms, new_role, "Rolle nicht zuweisbar")
    current = (
        await db.execute(
            select(OrgMembership).where(
                OrgMembership.id == member_id, OrgMembership.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if current is None:
        raise NotFoundError("Mitgliedschaft", member_id)
    current_role = await service.get_role_in_org(org_id, current.role_id)
    assert_role_manageable(perms, current_role, "Mitglied nicht änderbar")

    membership = await service.assign_role_to_member(org_id, member_id, role_id)
    await write_audit(
        db, org_id=org_id, actor_user=user, action="role_assigned",
        target_user_id=membership.user_id, target_role_id=role_id,
        impersonating=perms.impersonating,
    )
    return {
        "id": membership.id, "user_id": membership.user_id,
        "org_id": membership.org_id, "role_id": membership.role_id,
    }


# ============ Audit-Log ============

@router_org.get("/audit/log")
async def get_audit_log(
    org_id: int,
    perms: PermissionSet = Depends(require("role.view")),
    db: AsyncSession = Depends(get_db),
    limit: int = 100,
) -> list[dict]:
    """Audit-Log der letzten Rollen-/Permission-Änderungen."""
    from app.models.org_role import OrgRoleAudit
    result = await db.execute(
        select(OrgRoleAudit, User.username)
        .outerjoin(User, OrgRoleAudit.actor_user_id == User.id)
        .where(OrgRoleAudit.org_id == org_id)
        .order_by(OrgRoleAudit.created_at.desc())
        .limit(limit)
    )
    out = []
    for audit, actor_username in result.all():
        out.append({
            "id": audit.id,
            "actor_user_id": audit.actor_user_id,
            "actor_username": actor_username,
            "target_user_id": audit.target_user_id,
            "target_role_id": audit.target_role_id,
            "action": audit.action,
            "details": audit.details,
            "impersonating": audit.impersonating,
            "created_at": audit.created_at.isoformat(),
        })
    return out
