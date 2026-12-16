"""API-Endpoints fuer Palworld OptionSettings (PalWorldSettings.ini)."""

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
from app.core.permissions import GlobalRole, OrgRole, has_permission, has_permission_db
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.docker import docker_url
from app.services.docker import get_docker_client, read_container_file
from app.services.palworld_settings import (
    INI_PATH,
    defaults,
    parse_ini,
    schema_for_api,
    secret_keys,
    serialize_ini,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/palworld-settings",
    tags=["Palworld"],
)


def _check_perm(
    user: User,
    membership: OrgMembership,
    permission: str,
    role_permissions: list[str] | None = None,
) -> None:
    """Berechtigung prüfen oder PermissionDeniedError werfen (synchron, für Legacy).

    Verwendet has_permission_db für korrekte Prüfung mit Custom Roles.
    """
    # Super Admin hat immer Zugriff (schneller Pfad)
    if user.global_role == GlobalRole.SUPER_ADMIN:
        return

    # Owner hat immer Zugriff (schneller Pfad)
    if membership.is_owner:
        return

    # Wenn role_permissions nicht übergeben, versuche legacy_role zu prüfen
    if role_permissions is None and membership.legacy_role:
        from app.core.permissions import LEGACY_ORG_PERMISSIONS
        org_role = OrgRole(membership.legacy_role) if membership.legacy_role in OrgRole.__members__.values() else None
        if org_role:
            legacy_perms = LEGACY_ORG_PERMISSIONS.get(org_role, set())
            if "*" in legacy_perms or permission in legacy_perms:
                return
        raise PermissionDeniedError()

    # has_permission_db verwenden für Custom Roles
    if not has_permission_db(
        GlobalRole(user.global_role),
        membership.is_owner,
        role_permissions,
        permission,
    ):
        raise PermissionDeniedError()


async def _check_perm_async(
    db: AsyncSession,
    user: User,
    membership: OrgMembership | None,
    permission: str,
) -> None:
    """Backwards-compat Wrapper (D1) — siehe api/containers.py._check_perm_async."""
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
    if server.template_name != "palworld":
        raise AppError("WRONG_TEMPLATE", "Nur fuer Palworld-Server verfuegbar", 400)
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


def _read_ini(container) -> str | None:
    """INI aus Container lesen, None falls nicht vorhanden (Größe gedeckelt, 413)."""
    raw = read_container_file(container, INI_PATH)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


COMPILE_SCRIPT_PATH = "/home/steam/server/compile-settings.sh"
NOOP_SCRIPT = (
    "#!/bin/bash\n"
    "# Patched by NexusPanel: PalWorldSettings.ini wird vom Panel verwaltet,\n"
    "# damit Aenderungen nicht bei jedem Start ueberschrieben werden.\n"
    'echo "[NexusPanel] compile-settings.sh deaktiviert - INI wird vom Panel verwaltet"\n'
    "exit 0\n"
)


def _put_file(container, path: str, content: bytes, mode: int = 0o644) -> None:
    """Eine einzelne Datei via put_archive in den Container schreiben."""
    parent = posixpath.dirname(path)
    name = posixpath.basename(path)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(content)
        info.mode = mode
        info.mtime = int(datetime.now().timestamp())
        tar.addfile(info, io.BytesIO(content))
    if not container.put_archive(parent, tar_buf.getvalue()):
        raise AppError("WRITE_ERROR", f"Datei {path} konnte nicht geschrieben werden", 500)


def _neutralize_compile_script(container) -> bool:
    """compile-settings.sh durch No-Op ersetzen, damit unsere INI nicht ueberschrieben wird.

    Gibt True zurueck wenn erfolgreich oder bereits patched, False wenn nicht moeglich.
    """
    try:
        _put_file(container, COMPILE_SCRIPT_PATH, NOOP_SCRIPT.encode("utf-8"), mode=0o755)
        return True
    except Exception as e:
        logger.warning("compile-settings.sh konnte nicht patched werden: %s", e)
        return False


def patch_compile_script_by_id(container_id: str, *, base_url: str | None = None) -> bool:
    """compile-settings.sh in einem Container per ID patchen.

    Wird vom Recreate-Pfad aufgerufen, BEVOR der Container gestartet wird,
    damit die im Volume liegende PalWorldSettings.ini nicht beim ersten
    Start vom Image-Script aus ENV-Variablen ueberschrieben wird.
    """
    client = get_docker_client(base_url)
    try:
        container = client.containers.get(container_id)
    except NotFound:
        client.close()
        return False
    try:
        return _neutralize_compile_script(container)
    finally:
        client.close()


def write_ini_from_config_by_id(container_id: str, game_config: dict | None, *, base_url: str | None = None) -> bool:
    """PalWorldSettings.ini beim Recreate schreiben — vorhandene Werte erhalten.

    Wird vom Recreate-Pfad aufgerufen, NACHDEM compile-settings.sh
    neutralisiert wurde: das Image-Script wuerde die INI aus den
    ENV-Variablen erzeugen, ist aber ein No-Op — ohne diesen Schritt
    bleibt die INI leer und der Server laeuft mit Engine-Defaults
    (insbesondere RCONEnabled=False, womit Console/Spielerliste tot sind).

    Ablauf:
    - Existiert im (per Volume-Reuse gemounteten) Volume bereits eine gueltige
      INI, ist SIE die Basis — die vom Panel gespeicherten OptionSettings
      ueberleben damit den Recreate. Nur wenn keine/leere INI vorhanden ist,
      wird auf Defaults zurueckgefallen (Sicherheitsnetz fuer frische Server).
    - RCON (RCON_ENABLED/RCON_PORT) und AdminPassword werden immer aus der
      Container-ENV erzwungen, damit Console/Spielerliste nie kaputtgehen;
      ein leeres ADMIN_PASSWORD ueberschreibt den Bestand nicht.
    - game_config wirkt nur als Override fuer gueltige OptionSettings-Keys
      (Wizard-ENV-Keys wie SERVER_NAME/PLAYERS gehoeren nicht in die INI).
    """
    client = get_docker_client(base_url)
    try:
        container = client.containers.get(container_id)
    except NotFound:
        client.close()
        return False
    try:
        env_list = (container.attrs.get("Config") or {}).get("Env") or []
        env = dict(e.split("=", 1) for e in env_list if "=" in e)

        # Bereits im Volume liegende INI erhalten: sie ueberlebt den Recreate
        # (Volume-Reuse) und enthaelt die vom Panel gespeicherten OptionSettings.
        # Frueher hat dieser Write sie bedingungslos mit Defaults ueberschrieben —
        # dadurch gingen alle gespeicherten Einstellungen beim Recreate verloren.
        # Jetzt: vorhandene INI ist die Basis, nur wenn keine/leere INI existiert
        # fallen wir auf Defaults zurueck (Sicherheitsnetz, sonst RCON aus).
        existing_text = _read_ini(container)
        existing = parse_ini(existing_text) if existing_text else None
        if existing:
            merged = existing
        else:
            merged = defaults()

        # RCON + Admin-Passwort IMMER aus der Container-ENV erzwingen, damit
        # Console/Spielerliste nach dem Recreate nie kaputtgehen — unabhaengig
        # davon, was der Nutzer in der INI stehen hat. Das Admin-/RCON-Passwort
        # wird dabei nie durch einen leeren Wert ersetzt.
        if env.get("RCON_ENABLED", "").lower() in ("true", "1"):
            merged["RCONEnabled"] = True
        if env.get("RCON_PORT", "").isdigit():
            merged["RCONPort"] = int(env["RCON_PORT"])
        # Der Spiel-Port folgt dem Host-Port (Template: match_host_env PORT); die
        # Community-Liste nennt PublicPort — sonst stünde dort weiter 8211.
        if env.get("PORT", "").isdigit():
            merged["PublicPort"] = int(env["PORT"])
        if env.get("ADMIN_PASSWORD"):
            merged["AdminPassword"] = env["ADMIN_PASSWORD"]
        # Die allgemeinen Felder des Konfigurations-Tabs (Servername, Spielerzahl,
        # Beitrittspasswort) kamen nach dem ersten „Neu erstellen“ nie mehr an:
        # compile-settings.sh ist stillgelegt, und unten zählen nur INI-Schlüssel.
        if env.get("SERVER_NAME"):
            merged["ServerName"] = env["SERVER_NAME"]
        if env.get("PLAYERS", "").isdigit():
            merged["ServerPlayerMaxNum"] = int(env["PLAYERS"])
        # Nur ein gesetztes Passwort: Der Template-Standard ist leer und würde sonst
        # ein im Palworld-Tab vergebenes Beitrittspasswort bei jedem Recreate löschen.
        if env.get("SERVER_PASSWORD"):
            merged["ServerPassword"] = env["SERVER_PASSWORD"]

        # game_config nur als Override anwenden, soweit die Keys ueberhaupt
        # gueltige OptionSettings-Namen sind (die Wizard-ENV-Keys wie SERVER_NAME/
        # PLAYERS gehoeren nicht in die INI und wuerden sie nur mit Muell fuellen).
        valid_keys = set(defaults().keys())
        for k, v in (game_config or {}).items():
            if k in valid_keys:
                merged[k] = v

        _write_ini(container, serialize_ini(merged))
        return True
    except Exception as e:
        logger.warning("PalWorldSettings.ini konnte nicht geschrieben werden: %s", e)
        return False
    finally:
        client.close()


def _write_ini(container, content: str) -> None:
    """INI in Container schreiben (put_archive).

    Mode 0o444: read-only fuer alle. compile-settings.sh kann sie damit
    nicht mehr ueberschreiben. Das Webpanel selbst nutzt put_archive,
    welches den Mode aus dem Tar-Header setzt - also kein Problem.
    """
    _put_file(container, INI_PATH, content.encode("utf-8"), mode=0o444)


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
    """Aktuelle PalWorldSettings.ini lesen und mit Schema zurueckgeben."""
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server(db, org_id, server_id)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        text = await asyncio.to_thread(_read_ini, container)
    finally:
        client.close()
    if text is None:
        values = defaults()
        exists = False
    else:
        values = parse_ini(text)
        exists = True
    # M7: Admin-/RCON-Passwort nur mit `server.edit` im Klartext ausliefern.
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
    """PalWorldSettings.ini aus uebergebenen Werten neu schreiben."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    # Mit Defaults zusammenfuehren, damit fehlende Keys nicht verloren gehen
    merged = defaults()
    merged.update(body.values or {})
    content = serialize_ini(merged)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        # WICHTIG: compile-settings.sh des Images regeneriert die INI bei jedem Start
        # aus ENV-Variablen. Wir patchen sie zu einem No-Op, damit unsere INI persistiert.
        patched = await asyncio.to_thread(_neutralize_compile_script, container)
        await asyncio.to_thread(_write_ini, container, content)
    finally:
        client.close()
    await log_activity(
        db, user.id, "palworld.settings_save",
        target_type="server", target_id=server.id, target_name=server.name,
        org_id=org_id, details={"keys": len(merged), "compile_script_patched": patched},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "ok": True,
        "message": "PalWorldSettings.ini gespeichert. Server-Neustart erforderlich.",
        "compile_script_patched": patched,
    }
