"""Admin-Dashboard: Systemweite Statistiken fuer Super Admins."""

from datetime import datetime, timezone, timedelta
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.errors import PermissionDeniedError
from app.core.permissions import SYSTEM_ROLE_OWNER
from app.models.base import get_db
from app.models.user import User
from app.models.org_role import OrgRole
from app.models.organization import OrgMembership, Organization
from app.models.server import Server

# Whitelist fuer erlaubte Ordering-Spalten (verhindert SQL Injection)
ALLOWED_ORDER_COLUMNS: dict[str, list[str]] = {
    "user_growth": ["day", "count"],
    "server_growth": ["day", "count"],
    "top_orgs": ["cnt", "name"],
}

router = APIRouter(prefix="/api/admin", tags=["Admin Dashboard"])


def _require_super_admin(user: User) -> None:
    if user.global_role != "super_admin":
        raise PermissionDeniedError("Nur Super Admins haben Zugriff")


@router.get("/dashboard")
async def admin_dashboard(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Systemweite Statistiken: User, Orgs, Server, Wachstum."""
    _require_super_admin(user)

    # Gesamtzahlen
    total_users = (await db.execute(select(func.count(User.id)))).scalar() or 0
    total_orgs = (await db.execute(select(func.count(Organization.id)))).scalar() or 0
    total_servers = (await db.execute(select(func.count(Server.id)))).scalar() or 0

    # Server-Status-Verteilung
    status_rows = (await db.execute(
        select(Server.status, func.count(Server.id)).group_by(Server.status)
    )).all()
    server_by_status = {row[0]: row[1] for row in status_rows}

    # Ressourcen gesamt (zugewiesene CPU/RAM aller Server)
    res = await db.execute(
        select(func.sum(Server.cpu_limit), func.sum(Server.ram_limit_mb))
    )
    row = res.one()
    total_cpu_allocated = row[0] or 0
    total_ram_allocated_mb = row[1] or 0

    # User-Wachstum letzte 30 Tage (pro Tag)
    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
    growth_rows = (await db.execute(
        select(
            func.date(User.created_at).label("day"),
            func.count(User.id),
        )
        .where(User.created_at >= thirty_days_ago)
        .group_by(func.date(User.created_at))
        .order_by(func.date(User.created_at))
    )).all()
    user_growth = [{"date": str(row[0]), "count": row[1]} for row in growth_rows]

    # Server-Wachstum letzte 30 Tage
    srv_growth_rows = (await db.execute(
        select(
            func.date(Server.created_at).label("day"),
            func.count(Server.id),
        )
        .where(Server.created_at >= thirty_days_ago)
        .group_by(func.date(Server.created_at))
        .order_by(func.date(Server.created_at))
    )).all()
    server_growth = [{"date": str(row[0]), "count": row[1]} for row in srv_growth_rows]

    # Top Organisationen nach Serveranzahl
    top_orgs_rows = (await db.execute(
        select(Organization.name, func.count(Server.id).label("cnt"))
        .outerjoin(Server, Server.org_id == Organization.id)
        .group_by(Organization.id)
        .order_by(desc("cnt"))
        .limit(5)
    )).all()
    top_orgs = [{"name": row[0], "server_count": row[1]} for row in top_orgs_rows]

    return {
        "total_users": total_users,
        "total_orgs": total_orgs,
        "total_servers": total_servers,
        "server_by_status": server_by_status,
        "total_cpu_allocated": total_cpu_allocated,
        "total_ram_allocated_mb": total_ram_allocated_mb,
        "user_growth": user_growth,
        "server_growth": server_growth,
        "top_orgs": top_orgs,
    }


@router.get("/servers")
async def admin_list_servers(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Alle Server systemweit auflisten (fuer Backup/Schedule-Auswahl)."""
    _require_super_admin(user)

    result = await db.execute(
        select(Server, Organization.name.label("org_name"))
        .outerjoin(Organization, Server.org_id == Organization.id)
        .order_by(Server.name)
    )
    return [
        {
            "id": row.Server.id,
            "name": row.Server.name,
            "org_id": row.Server.org_id,
            "org_name": row.org_name,
            "status": row.Server.status,
            "container_id": row.Server.container_id,
        }
        for row in result.all()
    ]


@router.get("/org-members")
async def admin_org_members(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Mitgliedschaften aller Orgs in einer Abfrage (Admin-Orgs-Seite statt je Org
    `/api/orgs/{id}/members`). Gleiche Joins und Owner-Regel wie `list_members`."""
    _require_super_admin(user)

    result = await db.execute(
        select(OrgMembership.org_id, OrgMembership.user_id, OrgRole.slug)
        .join(User, OrgMembership.user_id == User.id)
        .join(OrgRole, OrgMembership.role_id == OrgRole.id)
    )
    return [
        {"org_id": org_id, "user_id": user_id, "is_owner": slug == SYSTEM_ROLE_OWNER}
        for org_id, user_id, slug in result.all()
    ]
