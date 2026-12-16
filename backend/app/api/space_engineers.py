"""API-Endpoints fuer Space Engineers: Server-Einstellungen + Mod-Verwaltung.

Einstellungen: GET/PUT auf die SpaceEngineers-Dedicated.cfg der Instanz
(analog api/factorio.py). Mods: eigener Tab im Frontend — Einzelmods und
Steam-Kollektionen; Kollektionen werden benannt in einer JSON-Datei im
Instanz-Verzeichnis gefuehrt (ueberlebt Recreate via Volume-Reuse) und
koennen per "Aktualisieren" fehlende Mods nachziehen.

Alle Aenderungen wirken erst nach einem Server-Neustart (der Dedicated
Server liest die cfg nur beim Start und laedt Workshop-Mods selbst).
"""

import asyncio
import io
import json
import logging
import posixpath
import re
import tarfile
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from docker.errors import NotFound

from app.api.activity import log_activity
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.docker import docker_url
from app.services.docker import get_docker_client, read_container_file
from app.services.se_config import (
    COLLECTIONS_FILENAME,
    CONFIG_FILENAME,
    INSTANCES_ROOT,
    defaults,
    has_password,
    merge_settings,
    parse_admins,
    parse_banned,
    parse_mods,
    parse_settings,
    schema_for_api,
    set_admins,
    set_banned,
    set_mods,
    set_password,
)
from app.services.steam_workshop import (
    SE_APP_ID,
    SteamWorkshopError,
    extract_workshop_id,
    get_collection_children,
    get_file_details,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/se",
    tags=["Space Engineers"],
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


async def _load_server(db: AsyncSession, org_id: int, server_id: int) -> Server:
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise AppError("SERVER_NOT_FOUND", "Server nicht gefunden", 404)
    # Praefix statt Gleichheit: Org-Templates duerfen den reservierten Slug nicht
    # tragen, Varianten wie "space_engineers_ng" nutzen aber dieselbe Config.
    if not (server.template_name or "").startswith("space_engineers"):
        raise AppError("WRONG_TEMPLATE", "Nur fuer Space-Engineers-Server verfuegbar", 400)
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


def _instance_dir(container) -> str:
    """Instanz-Verzeichnis aus der Container-ENV ableiten.

    Gleiche Filterung wie im Template-Startscript (tr -cd 'A-Za-z0-9_-'),
    damit Panel und Script garantiert denselben Pfad verwenden.
    """
    raw = "NexusSE"
    for entry in container.attrs.get("Config", {}).get("Env") or []:
        if entry.startswith("INSTANCE_NAME="):
            raw = entry.split("=", 1)[1]
            break
    inst = re.sub(r"[^A-Za-z0-9_-]", "", raw) or "NexusSE"
    return f"{INSTANCES_ROOT}/{inst}"


def _read_file(container, path: str) -> str | None:
    """Datei aus dem Container lesen, None falls nicht vorhanden (Größe gedeckelt, 413)."""
    raw = read_container_file(container, path)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _write_file(container, path: str, content: str) -> None:
    """Datei via put_archive in den Container schreiben."""
    data = content.encode("utf-8")
    parent = posixpath.dirname(path)
    name = posixpath.basename(path)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(datetime.now().timestamp())
        tar.addfile(info, io.BytesIO(data))
    if not container.put_archive(parent, tar_buf.getvalue()):
        raise AppError("WRITE_ERROR", f"Datei {path} konnte nicht geschrieben werden", 500)


def _read_cfg(container) -> tuple[str, str]:
    """Config lesen; Fehler wenn (noch) nicht vorhanden (Erstboot laeuft)."""
    cfg_path = f"{_instance_dir(container)}/{CONFIG_FILENAME}"
    text = _read_file(container, cfg_path)
    if text is None:
        raise AppError(
            "CONFIG_NOT_FOUND",
            "Instanz-Config existiert noch nicht — der erste Serverstart "
            "(inkl. Download) muss abgeschlossen sein.",
            409,
        )
    return cfg_path, text


def _read_collections(container) -> list[dict[str, Any]]:
    path = f"{_instance_dir(container)}/{COLLECTIONS_FILENAME}"
    text = _read_file(container, path)
    if not text:
        return []
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def _write_collections(container, collections: list[dict[str, Any]]) -> None:
    path = f"{_instance_dir(container)}/{COLLECTIONS_FILENAME}"
    _write_file(container, path, json.dumps(collections, indent=2, ensure_ascii=False) + "\n")


def _restart_hint() -> str:
    return "Aenderung gespeichert. Wirksam nach Server-Neustart."


# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------

class SaveSettingsRequest(BaseModel):
    values: dict[str, Any]


@router.get("/settings")
async def get_settings(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path = f"{_instance_dir(container)}/{CONFIG_FILENAME}"
        text = await asyncio.to_thread(_read_file, container, cfg_path)
    finally:
        client.close()
    if text is None:
        return {
            "schema": schema_for_api(),
            "values": defaults(),
            "exists": False,
            "password_set": False,
        }
    return {
        "schema": schema_for_api(),
        "values": parse_settings(text),
        "exists": True,
        # Der Klartext ist nicht rekonstruierbar (nur Hash+Salt in der cfg) —
        # das Frontend zeigt daher nur an, ob eins gesetzt ist.
        "password_set": has_password(text),
    }


class PasswordRequest(BaseModel):
    password: str | None = None


@router.put("/password")
async def set_join_password(
    org_id: int,
    server_id: int,
    body: PasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Beitrittspasswort setzen (Hash+Salt) oder mit leerem Wert entfernen."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    password = (body.password or "").strip()
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        new_text = set_password(text, password or None)
        await asyncio.to_thread(_write_file, container, cfg_path, new_text)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.password_set",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"cleared": not password},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "password_set": bool(password),
        "message": (
            "Beitrittspasswort gesetzt. " if password else "Beitrittspasswort entfernt. "
        ) + _restart_hint(),
    }


@router.put("/settings")
async def save_settings(
    org_id: int,
    server_id: int,
    body: SaveSettingsRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        try:
            content = merge_settings(text, body.values or {})
        except ValueError as exc:
            raise AppError("CONFIG_INVALID", f"Config nicht lesbar: {exc}", 422)
        await asyncio.to_thread(_write_file, container, cfg_path, content)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.settings_save",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"keys": len(body.values or {})},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True, "message": _restart_hint()}


# ---------------------------------------------------------------------------
# Mods
# ---------------------------------------------------------------------------

class AddModRequest(BaseModel):
    input: str  # Workshop-ID oder Steam-URL


class AddCollectionRequest(BaseModel):
    input: str  # Kollektions-ID oder Steam-URL


def _mods_payload(container) -> dict:
    _path, text = _read_cfg(container)
    return {"mods": parse_mods(text), "collections": _read_collections(container)}


@router.get("/mods")
async def list_mods(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        return await asyncio.to_thread(_mods_payload, container)
    finally:
        client.close()


@router.post("/mods")
async def add_mod(
    org_id: int,
    server_id: int,
    body: AddModRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)

    mod_id = extract_workshop_id(body.input)
    if mod_id is None:
        raise AppError("INVALID_ID", "Keine gueltige Workshop-ID oder Steam-URL", 422)

    try:
        details = (await asyncio.to_thread(get_file_details, [mod_id])).get(mod_id)
    except SteamWorkshopError as exc:
        raise AppError("STEAM_ERROR", str(exc), 502)
    if not details or details.get("result") != 1:
        raise AppError("MOD_NOT_FOUND", "Workshop-Item nicht gefunden oder privat", 404)
    if details.get("consumer_app_id") != SE_APP_ID:
        raise AppError("WRONG_APP", "Workshop-Item gehoert nicht zu Space Engineers", 422)
    if details.get("legacy"):
        raise AppError(
            "LEGACY_MOD",
            "Mod liegt im alten Workshop-Format (legacy .bin) vor — der "
            "Dedicated Server kann sie nicht herunterladen (Download-Timeout, "
            "Server startet nicht). Mod kann nicht hinzugefuegt werden.",
            422,
        )

    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        mods = parse_mods(text)
        if any(m["id"] == mod_id for m in mods):
            raise AppError("ALREADY_ADDED", "Mod ist bereits in der Liste", 409)
        mods.append({"id": mod_id, "name": details["title"] or f"Mod {mod_id}"})
        await asyncio.to_thread(_write_file, container, cfg_path, set_mods(text, mods))
        payload = await asyncio.to_thread(_mods_payload, container)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.mod_add",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"mod_id": mod_id, "title": details["title"]},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {**payload, "message": _restart_hint()}


@router.delete("/mods/{mod_id}")
async def remove_mod(
    org_id: int,
    server_id: int,
    mod_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        mods = parse_mods(text)
        remaining = [m for m in mods if m["id"] != mod_id]
        if len(remaining) == len(mods):
            raise AppError("MOD_NOT_FOUND", "Mod ist nicht in der Liste", 404)
        await asyncio.to_thread(_write_file, container, cfg_path, set_mods(text, remaining))
        payload = await asyncio.to_thread(_mods_payload, container)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.mod_remove",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"mod_id": mod_id},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {**payload, "message": _restart_hint()}


# ---------------------------------------------------------------------------
# Kollektionen
# ---------------------------------------------------------------------------

async def _sync_collection(container, collection_id: str) -> tuple[dict, int, int, list[str]]:
    """Fehlende Mods einer Kollektion in die cfg uebernehmen.

    Returns:
        (payload fuer die API, Anzahl neu hinzugefuegt, Anzahl uebersprungen,
         Titel der wegen Legacy-Format uebersprungenen Mods)
    """
    children = await asyncio.to_thread(get_collection_children, collection_id)
    details = await asyncio.to_thread(get_file_details, children + [collection_id])

    coll_info = details.get(collection_id) or {}
    coll_name = coll_info.get("title") or f"Kollektion {collection_id}"

    cfg_path, text = await asyncio.to_thread(_read_cfg, container)
    mods = parse_mods(text)
    present = {m["id"] for m in mods}

    added = 0
    skipped = 0
    legacy_titles: list[str] = []
    for child_id in children:
        info = details.get(child_id)
        if not info or info.get("result") != 1 or info.get("consumer_app_id") != SE_APP_ID:
            skipped += 1  # privat/geloescht/kein SE-Item (z. B. verschachtelte Kollektion)
            continue
        if info.get("legacy"):
            # Altes Workshop-Format: DS-Download laeuft in Timeout -> Crash-Loop
            skipped += 1
            legacy_titles.append(info["title"] or child_id)
            continue
        if child_id in present:
            continue
        mods.append({"id": child_id, "name": info["title"] or f"Mod {child_id}"})
        present.add(child_id)
        added += 1

    if added:
        await asyncio.to_thread(_write_file, container, cfg_path, set_mods(text, mods))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    collections = await asyncio.to_thread(_read_collections, container)
    entry = next((c for c in collections if c.get("id") == collection_id), None)
    if entry is None:
        entry = {"id": collection_id, "added_at": now}
        collections.append(entry)
    entry["name"] = coll_name
    entry["mod_count"] = len(children)
    entry["last_refresh"] = now
    await asyncio.to_thread(_write_collections, container, collections)

    payload = await asyncio.to_thread(_mods_payload, container)
    return payload, added, skipped, legacy_titles


def _sync_message(added: int, skipped: int, legacy_titles: list[str]) -> str:
    msg = f"{added} neue Mods uebernommen ({skipped} uebersprungen)."
    if legacy_titles:
        shown = ", ".join(legacy_titles[:5])
        more = f" (+{len(legacy_titles) - 5} weitere)" if len(legacy_titles) > 5 else ""
        msg += (
            f" Nicht unterstuetzt (altes Workshop-Format): {shown}{more}."
        )
    return msg + " " + _restart_hint()


@router.post("/collections")
async def add_collection(
    org_id: int,
    server_id: int,
    body: AddCollectionRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)

    collection_id = extract_workshop_id(body.input)
    if collection_id is None:
        raise AppError("INVALID_ID", "Keine gueltige Kollektions-ID oder Steam-URL", 422)

    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        try:
            payload, added, skipped, legacy_titles = await _sync_collection(container, collection_id)
        except SteamWorkshopError as exc:
            raise AppError("STEAM_ERROR", str(exc), 502)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.collection_add",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"collection_id": collection_id, "added": added},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        **payload,
        "added": added,
        "skipped": skipped,
        "message": _sync_message(added, skipped, legacy_titles),
    }


@router.post("/collections/{collection_id}/refresh")
async def refresh_collection(
    org_id: int,
    server_id: int,
    collection_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        known = {c.get("id") for c in await asyncio.to_thread(_read_collections, container)}
        if collection_id not in known:
            raise AppError("COLLECTION_NOT_FOUND", "Kollektion ist nicht hinterlegt", 404)
        try:
            payload, added, skipped, legacy_titles = await _sync_collection(container, collection_id)
        except SteamWorkshopError as exc:
            raise AppError("STEAM_ERROR", str(exc), 502)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.collection_refresh",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"collection_id": collection_id, "added": added},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        **payload,
        "added": added,
        "skipped": skipped,
        "message": (
            _sync_message(added, skipped, legacy_titles)
            if added else "Keine neuen Mods in der Kollektion."
        ),
    }


# ---------------------------------------------------------------------------
# Administratoren + Banns (Config-Listen)
#
# Space Engineers hat kein RCON, und die VRage Remote API ist unter Wine
# unbrauchbar: Keen nutzt Windows' http.sys (HttpListener), das Wine nicht
# implementiert — der Port lauscht, beantwortet aber keine Requests
# (verifiziert 2026-07-25: TCP-Connect OK, HTTP-Timeout). Verwaltung laeuft
# deshalb ueber die Listen der Instanz-Config; wirksam nach Neustart.
# ---------------------------------------------------------------------------

class AdminsRequest(BaseModel):
    admins: list[str]


@router.get("/admins")
async def get_admins(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin- und Bann-Liste aus der Instanz-Config."""
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        _path, text = await asyncio.to_thread(_read_cfg, container)
    finally:
        client.close()
    return {"admins": parse_admins(text), "banned": parse_banned(text)}


def _clean_ids(ids: list[str]) -> list[str]:
    cleaned: list[str] = []
    for sid in ids:
        sid = str(sid).strip()
        # SteamID64 sind 17-stellig; wir lassen >=10 zu, um nicht an
        # Sonderfaellen zu scheitern, fangen aber Tippfehler ab.
        if not sid.isdigit() or len(sid) < 10:
            raise AppError("INVALID_ID", f"Keine gueltige SteamID64: {sid!r}", 422)
        if sid not in cleaned:
            cleaned.append(sid)
    return cleaned


@router.put("/admins")
async def put_admins(
    org_id: int,
    server_id: int,
    body: AdminsRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Administratoren-Liste (SteamID64) komplett setzen. Wirksam nach Neustart."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    cleaned = _clean_ids(body.admins)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        new_text = set_admins(text, cleaned)
        await asyncio.to_thread(_write_file, container, cfg_path, new_text)
        banned = parse_banned(new_text)
    finally:
        client.close()
    await log_activity(
        db, user.id, "se.admins_update",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"count": len(cleaned)},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "admins": cleaned,
        "banned": banned,
        "message": "Admin-Liste gespeichert. " + _restart_hint(),
    }


class BannedRequest(BaseModel):
    banned: list[str]


@router.put("/banned")
async def put_banned(
    org_id: int,
    server_id: int,
    body: BannedRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Bann-Liste (SteamID64) komplett setzen. Wirksam nach Neustart."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    cleaned = _clean_ids(body.banned)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        cfg_path, text = await asyncio.to_thread(_read_cfg, container)
        new_text = set_banned(text, cleaned)
        await asyncio.to_thread(_write_file, container, cfg_path, new_text)
        admins = parse_admins(new_text)
    finally:
        client.close()
    await log_activity(
        db, user.id, "se.banned_update",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"count": len(cleaned)},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "admins": admins,
        "banned": cleaned,
        "message": "Bann-Liste gespeichert. " + _restart_hint(),
    }


@router.delete("/collections/{collection_id}")
async def remove_collection(
    org_id: int,
    server_id: int,
    collection_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Kollektion aus der Verwaltung nehmen. Bereits uebernommene Mods bleiben."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        collections = await asyncio.to_thread(_read_collections, container)
        remaining = [c for c in collections if c.get("id") != collection_id]
        if len(remaining) == len(collections):
            raise AppError("COLLECTION_NOT_FOUND", "Kollektion ist nicht hinterlegt", 404)
        await asyncio.to_thread(_write_collections, container, remaining)
        payload = await asyncio.to_thread(_mods_payload, container)
    finally:
        client.close()

    await log_activity(
        db, user.id, "se.collection_remove",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"collection_id": collection_id},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {**payload, "message": "Kollektion entfernt (Mods bleiben in der Liste)."}
