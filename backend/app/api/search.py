"""Globale Suche über Server, User und Organisationen."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.permissions import GlobalRole
from app.models.base import get_db
from app.models.organization import Organization, OrgMembership
from app.models.server import Server
from app.models.user import User

router = APIRouter(prefix="/api/search", tags=["Suche"])


@router.get("")
async def global_search(
    q: str = Query(..., min_length=1, max_length=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Globale Suche über Server, User, Orgs."""
    pattern = f"%{q}%"
    results: dict = {"servers": [], "users": [], "organizations": []}

    # Orgs des Users ermitteln
    if user.global_role == GlobalRole.SUPER_ADMIN:
        # Admin sieht alles
        org_ids = None
    else:
        memberships = await db.execute(
            select(OrgMembership.org_id).where(OrgMembership.user_id == user.id)
        )
        org_ids = [m for m in memberships.scalars().all()]

    # Server suchen
    server_query = select(Server).where(
        or_(Server.name.ilike(pattern), Server.domain.ilike(pattern), Server.template_name.ilike(pattern))
    )
    if org_ids is not None:
        server_query = server_query.where(Server.org_id.in_(org_ids))
    server_query = server_query.limit(10)
    server_result = await db.execute(server_query)
    results["servers"] = [
        {"id": s.id, "org_id": s.org_id, "name": s.name, "status": s.status, "domain": s.domain, "template_name": s.template_name}
        for s in server_result.scalars().all()
    ]

    # User suchen (nur Admins)
    if user.global_role == GlobalRole.SUPER_ADMIN:
        user_query = select(User).where(
            or_(User.username.ilike(pattern), User.email.ilike(pattern))
        ).limit(10)
        user_result = await db.execute(user_query)
        results["users"] = [
            {"id": u.id, "username": u.username, "email": u.email, "global_role": u.global_role}
            for u in user_result.scalars().all()
        ]

    # Organisationen suchen
    org_query = select(Organization).where(
        or_(Organization.name.ilike(pattern), Organization.slug.ilike(pattern))
    )
    if org_ids is not None:
        org_query = org_query.where(Organization.id.in_(org_ids))
    org_query = org_query.limit(10)
    org_result = await db.execute(org_query)
    results["organizations"] = [
        {"id": o.id, "name": o.name, "slug": o.slug}
        for o in org_result.scalars().all()
    ]

    return results
