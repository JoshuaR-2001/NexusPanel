"""Server-Statistik-Endpoints für Live-Monitoring."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import asyncio

from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import NotFoundError
from app.core.permissions import check_permission_async
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.api_keys import api_key_access
from app.services.docker import docker_url, get_container_stats
from app.services.live_sampler import latest_stats, stats_history

router = APIRouter(prefix="/api/orgs/{org_id}/servers", tags=["Stats"])


@router.get("/{server_id}/stats")
@api_key_access("lesen")
async def server_stats(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Live-Statistiken eines Servers (CPU, RAM). Braucht `server.view`."""
    await check_permission_async(db, user, org_id, "server.view")
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    if not server.container_id:
        return {"cpu_percent": 0, "cpu_cores": 0, "cpu_limit": server.cpu_limit,
                "memory_usage_mb": 0, "memory_limit_mb": 0, "status": server.status}

    # Laufende Server misst der Live-Sampler ohnehin alle paar Sekunden. Dessen
    # jüngsten Wert nehmen: eine eigene Docker-Abfrage dauert 1–2 s, und so lange
    # stand im Monitoring-Tab „Lade Statistiken…“.
    if server.status in ("running", "starting") and (latest := latest_stats(server_id)) is not None:
        return latest

    stats = await asyncio.to_thread(
        get_container_stats, server.container_id, base_url=docker_url(server.node_id), cpu_limit=server.cpu_limit
    )
    return stats


@router.get("/{server_id}/stats/history")
@api_key_access("lesen")
async def server_stats_history(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """CPU- und RAM-Verlauf der letzten 30 Minuten (Messpunkte des Live-Samplers). Braucht `server.view`."""
    await check_permission_async(db, user, org_id, "server.view")
    result = await db.execute(
        select(Server.id).where(Server.id == server_id, Server.org_id == org_id)
    )
    if result.scalar_one_or_none() is None:
        raise NotFoundError("Server", server_id)
    return stats_history(server_id)
