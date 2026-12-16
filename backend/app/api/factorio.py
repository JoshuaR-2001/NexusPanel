"""API-Endpoints fuer Factorios server-settings.json."""

import asyncio
import io
import logging
import posixpath
import tarfile
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from docker.errors import NotFound

from app.api.activity import log_activity
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, PermissionDeniedError
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.docker import docker_url
from app.services.docker import get_docker_client, read_container_file
from app.services.factorio_settings import (
    SETTINGS_PATH,
    defaults,
    merge_settings,
    parse_settings,
    schema_for_api,
    secret_keys,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/factorio-settings",
    tags=["Factorio"],
)


async def _check_perm_async(
    db: AsyncSession,
    user: User,
    membership: OrgMembership | None,
    permission: str,
) -> None:
    from app.core.permissions import check_permission_async
    org_id = membership.org_id if membership is not None else 0
    await check_permission_async(db, user, org_id, permission)


async def _mask_secrets_for_reader(
    db: AsyncSession,
    user: User,
    org_id: int,
    values: dict,
    secret_ks: set[str],
) -> dict:
    """Geheime Feldwerte leeren, wenn der Aufrufer nicht `server.edit` hat (M7)."""
    from app.core.permissions import check_permission_async
    try:
        await check_permission_async(db, user, org_id, "server.edit")
        return values
    except PermissionDeniedError:
        return {k: ("" if k in secret_ks else v) for k, v in values.items()}


async def _load_server(db: AsyncSession, org_id: int, server_id: int) -> Server:
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise AppError("SERVER_NOT_FOUND", "Server nicht gefunden", 404)
    if server.template_name != "factorio":
        raise AppError("WRONG_TEMPLATE", "Nur fuer Factorio-Server verfuegbar", 400)
    return server


def _ensure_container(server: Server):
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)
    client = get_docker_client(docker_url(server.node_id))
    try:
        return client, client.containers.get(server.container_id)
    except NotFound:
        client.close()
        raise AppError("CONTAINER_NOT_FOUND", "Container nicht gefunden", 404)


def _read_settings(container) -> str | None:
    """server-settings.json aus dem Container lesen, None falls nicht vorhanden (Größe gedeckelt, 413)."""
    raw = read_container_file(container, SETTINGS_PATH)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _write_settings(container, content: str) -> None:
    """server-settings.json via put_archive in den Container schreiben."""
    data = content.encode("utf-8")
    parent = posixpath.dirname(SETTINGS_PATH)
    name = posixpath.basename(SETTINGS_PATH)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(datetime.now().timestamp())
        tar.addfile(info, io.BytesIO(data))
    if not container.put_archive(parent, tar_buf.getvalue()):
        raise AppError(
            "WRITE_ERROR", f"Datei {SETTINGS_PATH} konnte nicht geschrieben werden", 500
        )


class SaveRequest(BaseModel):
    values: dict[str, Any]


@router.get("")
async def get_settings(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Aktuelle server-settings.json lesen und mit Schema zurueckgeben."""
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        text = await asyncio.to_thread(_read_settings, container)
    finally:
        client.close()
    if text is None:
        values = defaults()
        exists = False
    else:
        values = parse_settings(text)
        exists = True
    # M7: Geheime Felder (Server-Passwort, Factorio.com-Token) nur mit
    # `server.edit` im Klartext ausliefern — sonst könnten Viewer/Guest sie hier
    # abgreifen, obwohl der Dateizugriff gesperrt ist.
    values = await _mask_secrets_for_reader(db, user, org_id, values, secret_keys())
    return {"schema": schema_for_api(), "values": values, "exists": exists}


@router.put("")
async def save_settings(
    org_id: int,
    server_id: int,
    body: SaveRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Werte in die bestehende server-settings.json einpflegen."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        # Original lesen, damit Felder ausserhalb des Panel-Schemas
        # (u. a. die _comment_*-Hinweise) erhalten bleiben.
        original = await asyncio.to_thread(_read_settings, container)
        content = merge_settings(original, body.values or {})
        await asyncio.to_thread(_write_settings, container, content)
    finally:
        client.close()

    await log_activity(
        db, user.id, "factorio.settings_save",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"keys": len(body.values or {})},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "ok": True,
        "message": "server-settings.json gespeichert. Server-Neustart erforderlich.",
    }
