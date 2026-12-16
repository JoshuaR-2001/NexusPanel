"""Einladungs-Endpoints: eigene Einladungen ansehen, annehmen oder ablehnen."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import SYSTEM_ROLE_MEMBER
from app.models.base import get_db
from app.models.organization import OrgMembership, Organization
from app.models.org_invite import OrgInvite
from app.models.user import User
from app.services.role_service import RoleService

router = APIRouter(prefix="/api/invites", tags=["Einladungen"])


@router.get("")
async def list_my_invites(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Eigene offene Einladungen mit Org-Name auflisten."""
    result = await db.execute(
        select(OrgInvite, Organization.name, User.username)
        .join(Organization, OrgInvite.org_id == Organization.id)
        .join(User, OrgInvite.invited_by == User.id)
        .where(OrgInvite.user_id == user.id, OrgInvite.status == "pending")
        .order_by(OrgInvite.created_at.desc())
    )
    invites = []
    for row in result.all():
        inv = row[0]
        invites.append({
            "id": inv.id,
            "org_id": inv.org_id,
            "org_name": row[1],
            "role": inv.role,
            "invited_by": row[2],
            "created_at": inv.created_at.isoformat(),
        })
    return invites


@router.post("/{invite_id}/accept", status_code=200)
async def accept_invite(
    invite_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Einladung annehmen — User wird als Mitglied hinzugefügt."""
    result = await db.execute(select(OrgInvite).where(OrgInvite.id == invite_id))
    invite = result.scalar_one_or_none()
    if invite is None:
        raise NotFoundError("Einladung", invite_id)
    if invite.user_id != user.id:
        raise PermissionDeniedError("Diese Einladung gehört dir nicht")
    if invite.status != "pending":
        raise PermissionDeniedError("Einladung wurde bereits bearbeitet")

    # Mitgliedschaft anlegen (falls nicht schon vorhanden)
    existing = await db.execute(
        select(OrgMembership).where(
            OrgMembership.user_id == user.id,
            OrgMembership.org_id == invite.org_id,
        )
    )
    if existing.scalar_one_or_none() is None:
        # Rolle der Einladung (Slug) auf die OrgRole der Org auflösen.
        # legacy_role/is_owner sind seit dem Rollen-Refactor read-only Properties —
        # eine Membership wird ausschließlich über role_id angelegt (Fix 2026-07-25).
        service = RoleService(db)
        role = await service.get_role_by_slug(invite.org_id, invite.role)
        if role is None:
            role = await service.get_role_by_slug(invite.org_id, SYSTEM_ROLE_MEMBER)
        if role is None:
            raise AppError("ROLE_NOT_FOUND", "Die Rolle der Einladung existiert in der Organisation nicht mehr", 400)
        db.add(OrgMembership(user_id=user.id, org_id=invite.org_id, role_id=role.id))

    invite.status = "accepted"
    await db.flush()
    return {"status": "accepted", "org_id": invite.org_id}


@router.post("/{invite_id}/decline", status_code=200)
async def decline_invite(
    invite_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Einladung ablehnen."""
    result = await db.execute(select(OrgInvite).where(OrgInvite.id == invite_id))
    invite = result.scalar_one_or_none()
    if invite is None:
        raise NotFoundError("Einladung", invite_id)
    if invite.user_id != user.id:
        raise PermissionDeniedError("Diese Einladung gehört dir nicht")
    if invite.status != "pending":
        raise PermissionDeniedError("Einladung wurde bereits bearbeitet")

    invite.status = "declined"
    await db.flush()
    return {"status": "declined"}
