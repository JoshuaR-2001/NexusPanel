"""Spieler-Endpoints: Spielerliste und RCON-Befehle."""

import asyncio
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, NotFoundError
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.api_keys import api_key_access
from app.services.players_service import fetch_players, get_container_name
from app.services.rcon import RconError
from app.services.rcon_adapters import execute as execute_command
from app.services.rcon_config import resolve_rcon
from app.services.templates import get_effective_template

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orgs/{org_id}/servers/{server_id}", tags=["Spieler"])


async def _check_perm(
    db: AsyncSession,
    user: User,
    membership: OrgMembership | None,
    permission: str,
) -> None:
    """Berechtigung im Org-Kontext prüfen.

    S6 (2026-07-25): Lief vorher über `has_permission` mit
    `membership.legacy_role`. Diese Property bildet jede Custom-/Template-Rolle
    pauschal auf "member" ab — Rollen unterhalb von Mitglied bekamen dadurch
    Member-Rechte (u. a. `server.view` für die Spielerliste), die ihre Rolle
    gar nicht vergibt. Jetzt derselbe Resolver wie im Rest der API.

    Super-Admins haben keine Membership (Bypass in `resolve_permissions`);
    für sie reicht `org_id=0`, analog `check_permission_async`.
    """
    from app.core.permissions import check_permission_async

    org_id = membership.org_id if membership is not None else 0
    await check_permission_async(db, user, org_id, permission)


class RconCommand(BaseModel):
    command: str


@router.get("/players")
@api_key_access("lesen")
async def list_players(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Spielerliste über RCON abrufen."""
    await _check_perm(db, user, membership, "server.view")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    return await fetch_players(db, server)


@router.post("/rcon")
@api_key_access("rcon")
async def send_rcon_command(
    org_id: int,
    server_id: int,
    data: RconCommand,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """RCON-Befehl an den Server senden."""
    await _check_perm(db, user, membership, "server.console")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    if not server.container_id or server.status != "running":
        raise AppError("SERVER_OFFLINE", "Server ist nicht gestartet", 400)

    template = await get_effective_template(db, server.template_name, server.org_id)
    rcon = resolve_rcon(template, server)

    if not rcon.available:
        raise AppError(
            "RCON_NOT_CONFIGURED",
            "Für diesen Server ist kein Befehlskanal konfiguriert",
            400,
        )

    try:
        logger.info("RCON command (%s): %s", rcon.protocol, data.command)
        response = await execute_command(
            await asyncio.to_thread(rcon.target_for, server),
            data.command,
        )
        logger.info("RCON response: %s", response)
        return {"response": response, "protocol": rcon.protocol}
    except RconError as e:
        raise AppError("RCON_ERROR", str(e), 500) from e
