"""Container/Server-Endpoints: CRUD und Aktionen."""

import asyncio
import json
import logging

import os
import re
import secrets
import uuid
from pathlib import Path as _FsPath

from fastapi import APIRouter, Depends, Query, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole, OrgRole, has_permission, has_permission_db
from app.models.base import get_db
from app.models.organization import OrgMembership, Organization
from app.models.server import Server
from app.models.user import User
from app.schemas.server import ServerAction, ServerCreate, ServerResponse, ServerUpdate
from pydantic import BaseModel, Field
from app.services.docker import docker_url
from app.services.docker import (
    create_container,
    STOP_TIMEOUT,
    STOP_TIMEOUT_GRACEFUL,
    get_container_status,
    get_container_volume_mounts,
    get_panel_status,
    ensure_image,
    ImageLabelsRejected,
    ImageUnavailable,
    remove_container,
    restart_container,
    start_container,
    stop_container,
)
from app.api.activity import log_activity
from app.services.docker import get_container_logs, write_file_in_container
from app.services.api_keys import api_key_access
from app.services.traefik import (
    BASE_DOMAIN,
    allocate_ports,
    build_container_config,
    find_used_ports,
    generate_random_subdomain,
    sync_allocated_ports,
    validate_subdomain,
)
from app.services.templates import get_effective_template, get_template
# Einzige Definition der Modpack-Schlüssel — siehe services/mods.py.
from app.services.mods import MODPACK_TYPES, merge_game_config
from app.services.notifications import create_notification
from app.services.role_service import get_org_owner_user_id
from app.services import quota
from app.services.rcon_config import declares_rcon
from app.services.graceful_stop import send_stop_command
from app.services.event_topics import publish_server_event
from app.services.docker_events import actions_in_flight
from app.services.server_notifications import notify_org_members

logger = logging.getLogger(__name__)

# Überschrift der Benachrichtigung je Panel-Aktion. Bewusst als Zustandsaussage
# formuliert („wurde gestartet") — auf einem Sperrbildschirm sieht man oft nur
# den Titel, der muss allein schon etwas sagen.
_ACTION_TITLES = {
    "start": "Server gestartet",
    "stop": "Server gestoppt",
    "restart": "Server neu gestartet",
}

router = APIRouter(prefix="/api/orgs/{org_id}/servers", tags=["Server"])

# M6: Schlüssel, deren Werte im Activity-Log/den API-Antworten nie im Klartext
# stehen dürfen (RCON-/Admin-Passwörter, Steam-/GSLT-Tokens, API-Keys).
# `pw`/`pwd` deckt Varianten wie CS2_RCONPW und CS2_PW ab, `rcon`/`admin` die
# passwortnahen Felder; im Log lieber zu viel als zu wenig maskieren.
_SECRET_KEY_RE = re.compile(
    r"pass|passwd|pwd|pw|secret|token|key|gslt|rcon|admin", re.IGNORECASE
)


def _redact_config(value):
    """Maskiert geheime Felder in einer game_config (dict oder JSON-String).

    Das Activity-Log ist für jedes Org-Mitglied lesbar; ohne diese Maskierung
    landeten `RCON_PASSWORD`, `ADMIN_PASSWORD`, `SRCDS_TOKEN` & Co. dort im
    Klartext. Unbekannte/nicht-Dict-Werte werden unverändert zurückgegeben.
    """
    obj = value
    if isinstance(value, str):
        try:
            obj = json.loads(value)
        except (json.JSONDecodeError, TypeError, ValueError):
            return value
    if not isinstance(obj, dict):
        return value
    return {
        k: ("***" if isinstance(k, str) and _SECRET_KEY_RE.search(k) else v)
        for k, v in obj.items()
    }


def _check_perm(
    user: User,
    membership: OrgMembership,
    permission: str,
    role_permissions: list[str] | None = None,
) -> None:
    """Berechtigung prüfen oder PermissionDeniedError werfen (synchron, für Legacy).

    Verwendet has_permission_db für korrekte Prüfung mit Custom Roles.
    Wenn role_permissions nicht übergeben wird, wird Legacy Fallback verwendet.

    Args:
        user: Aktueller Benutzer
        membership: Org-Mitgliedschaft
        permission: Zu prüfende Berechtigung
        role_permissions: Berechtigungen aus Custom Role (optional, wenn None wird legacy_role geprüft)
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
    """Backwards-compat Wrapper (D1).

    Delegiert an `core.permissions.check_permission_async`. Die alte lokale
    Implementierung wurde entfernt, damit alle API-Module dieselbe Semantik
    (via `resolve_permissions`) haben. Signatur bleibt für Aufrufer stabil.

    `org_id` wird aus der Membership abgeleitet. Für Super-Admins ohne
    Membership (Bypass) reicht `org_id=0`, weil `resolve_permissions` dann
    ohnehin PERMISSION_SET_ALL zurückgibt, ohne die Org zu laden.
    """
    from app.core.permissions import check_permission_async
    org_id = membership.org_id if membership is not None else 0
    await check_permission_async(db, user, org_id, permission)


async def _ensure_image(template: dict, base_url: str | None) -> None:
    """Image des Templates auf dem Node bereitstellen; verständlicher Fehler, wenn es fehlt."""
    try:
        await asyncio.to_thread(ensure_image, template["image"], base_url=base_url)
    except ImageUnavailable as exc:
        raise AppError("IMAGE_UNAVAILABLE", str(exc), 409) from exc
    except ImageLabelsRejected as exc:
        raise AppError("IMAGE_LABELS_REJECTED", str(exc), 409) from exc


@router.get("/check-subdomain")
async def check_subdomain(
    org_id: int,
    subdomain: str,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Prüft ob eine Subdomain verfügbar ist."""
    domain = validate_subdomain(subdomain)
    if domain is None:
        return {"available": False, "domain": None, "reason": "Ungültige Subdomain (nur a-z, 0-9, Bindestriche)"}

    # Prüfen ob die Domain bereits vergeben ist
    result = await db.execute(select(Server).where(Server.domain == domain))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return {"available": False, "domain": domain, "reason": "Diese Subdomain ist bereits vergeben"}

    return {"available": True, "domain": domain, "reason": None}


@router.get("", response_model=list[ServerResponse])
@api_key_access("lesen")
async def list_servers(
    org_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[Server]:
    """Alle Server einer Organisation auflisten."""
    await _check_perm_async(db, user, membership, "server.view")

    result = await db.execute(
        select(Server).where(Server.org_id == org_id).order_by(Server.id)
    )
    return list(result.scalars().all())


def _ensure_not_migrating(server: Server) -> None:
    """Während eines Umzugs ist der Server gesperrt — sonst zieht ihm eine
    parallele Aktion den Container unter den Füßen weg."""
    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)


@router.post("", response_model=ServerResponse, status_code=201)
@api_key_access("erstellen")
async def create_server(
    org_id: int,
    data: ServerCreate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Neuen Server in der Organisation erstellen."""
    await _check_perm_async(db, user, membership, "server.create")

    # Org-Limits prüfen
    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)

    # Org-Kontingent, Regionsfreigabe und Node-Kapazität (services/quota.py)
    target_node = await quota.check_placement(
        db, org, data.cpu_limit, data.ram_limit_mb, region_id=data.region_id
    )

    if data.template_name == "python_runner" and not target_node.is_local:
        raise AppError("RUNNER_LOCAL_ONLY", "Python-Runner laufen nur in der Region des Masters", 400)

    # Template laden — DB-first (ADR 0002), python_runner weiterhin YAML
    # (der Runner-Builder braucht YAML-Felder, die das DB-Shape nicht liefert).
    # Ohne DB-first ließen sich org-eigene Builder-Templates zwar auflisten,
    # aber nicht anlegen (400 TEMPLATE_NOT_FOUND) — Fix 2026-07-25.
    if data.template_name == "python_runner":
        template = get_template(data.template_name)
    else:
        template = await get_effective_template(db, data.template_name, org_id)
    if template is None:
        raise AppError(
            "TEMPLATE_NOT_FOUND",
            f"Template '{data.template_name}' nicht gefunden",
            400,
        )

    # H8: Pro Server ein zufälliges RCON-Passwort erzeugen, statt das feste
    # Template-Default (z.B. `nexus-rcon`) zu übernehmen. Andernfalls könnte ein
    # Mandant mit dem allgemein bekannten Default die Konsole eines fremden
    # Servers im selben Docker-Netz übernehmen. Nur für passwortbasiertes
    # Source-RCON und nur, wenn der Nutzer nicht selbst eines gesetzt hat — das
    # Panel liest das Passwort intern aus der game_config, für den Nutzer bleibt
    # es transparent.
    _rcon_cfg = (template or {}).get("rcon") or {}
    if declares_rcon(template) and str(_rcon_cfg.get("protocol") or "source").lower() == "source":
        _pw_env = str(_rcon_cfg.get("password_env") or "RCON_PASSWORD")
        # Der bekannte Template-Default (aus environment[pw_env] bzw. rcon.password).
        # Der Wizard sendet ALLE Feld-Defaults mit, also käme das feste
        # `nexus-rcon` sonst durch — deshalb wird nicht nur bei leerem, sondern
        # auch bei „== Default"-Wert ein zufälliges Passwort erzeugt.
        _tmpl_default_pw = str(
            (template.get("environment") or {}).get(_pw_env)
            or _rcon_cfg.get("password")
            or ""
        )
        _gc = dict(data.game_config or {})
        _current_pw = str(_gc.get(_pw_env) or "")
        if not _current_pw or _current_pw == _tmpl_default_pw:
            _gc[_pw_env] = secrets.token_urlsafe(24)
            data.game_config = _gc

    # Subdomain validieren oder zufällige generieren
    if data.domain:
        resolved_domain = validate_subdomain(data.domain)
        if resolved_domain is None:
            raise AppError("INVALID_DOMAIN", "Ungültige Subdomain (nur a-z, 0-9, Bindestriche erlaubt)", 400)
        existing = await db.execute(select(Server).where(Server.domain == resolved_domain))
        if existing.scalar_one_or_none() is not None:
            raise AppError("DOMAIN_TAKEN", f"Die Subdomain '{resolved_domain}' ist bereits vergeben", 400)
    else:
        # Zufällige Subdomain generieren und Verfügbarkeit sicherstellen
        for _ in range(10):
            random_sub = generate_random_subdomain()
            resolved_domain = f"{random_sub}.{BASE_DOMAIN}"
            existing = await db.execute(select(Server).where(Server.domain == resolved_domain))
            if existing.scalar_one_or_none() is None:
                break
        else:
            raise AppError("DOMAIN_ERROR", "Konnte keine freie Subdomain generieren", 500)

    # Freie Ports zuweisen (alle Server global abfragen)
    # Nur die beiden nötigen Spalten statt ganzer Server-Objekte
    all_servers = (await db.execute(select(Server.node_id, Server.port_mappings))).all()
    # Host-Ports sind je Node eindeutig, nicht panelweit.
    used_ports = find_used_ports([s for s in all_servers if docker_url(s.node_id) == docker_url(target_node.id)])
    allocated_ports = allocate_ports(template, used_ports)

    # Image vorab bereitstellen: Fehlt es (lokal gebautes Image auf diesem Node
    # nicht gebaut), bekäme der Nutzer sonst nur einen Server im Status „error“.
    await _ensure_image(template, docker_url(target_node.id))

    server = Server(
        org_id=org_id,
        name=data.name,
        template_name=data.template_name,
        node_id=target_node.id,
        cpu_limit=data.cpu_limit,
        ram_limit_mb=data.ram_limit_mb,
        domain=resolved_domain,
        port_mappings=json.dumps(allocated_ports),
        game_config=json.dumps(data.game_config) if data.game_config else None,
        status="creating",
    )
    db.add(server)
    await db.flush()
    await db.refresh(server)

    # Docker-Container erstellen und starten
    try:
        container_config = build_container_config(
            template=template,
            server_name=f"s{server.id}-{data.name}",
            domain=resolved_domain,
            game_config=data.game_config,
            cpu_limit=data.cpu_limit,
            ram_limit_mb=data.ram_limit_mb,
            allocated_ports=allocated_ports,
        )
        container_id = await asyncio.to_thread(create_container, container_config, base_url=docker_url(server.node_id))
        server.container_id = container_id
        server.status = "stopped"
        logger.info("Container %s erstellt für Server %s", container_id[:12], server.id)

        # Container direkt starten
        started = await asyncio.to_thread(start_container, container_id, base_url=docker_url(server.node_id))
        if started:
            server.status = "running"
            logger.info("Container %s gestartet", container_id[:12])
    except Exception as e:
        logger.error("Docker-Fehler beim Erstellen von Server %s: %s", server.id, e)
        server.status = "error"

    await log_activity(
        db=db,
        user_id=user.id,
        action="server.create",
        target_type="server",
        target_id=server.id,
        target_name=server.name,
        org_id=org_id,
        details={
            "name": server.name,
            "template_name": server.template_name,
            "cpu_limit": server.cpu_limit,
            "ram_limit_mb": server.ram_limit_mb,
            "domain": server.domain,
            "ports": allocated_ports,
            "status": server.status,
        },
    )
    await db.commit()
    await db.refresh(server)
    publish_server_event(server, "server.created")
    return server


@router.get("/{server_id}", response_model=ServerResponse)
@api_key_access("lesen")
async def get_server(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Server nach ID abrufen."""
    await _check_perm_async(db, user, membership, "server.view")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    return server


@router.put("/{server_id}", response_model=ServerResponse)
async def update_server(
    org_id: int,
    server_id: int,
    data: ServerUpdate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Server-Konfiguration aktualisieren."""
    await _check_perm_async(db, user, membership, "server.edit")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)

    update_data = data.model_dump(exclude_unset=True)

    # Vorher-Werte für die geänderten Felder erfassen (für Activity-Log)
    tracked_fields = ("name", "cpu_limit", "ram_limit_mb", "domain", "game_config")
    old_values = {f: getattr(server, f) for f in tracked_fields if f in update_data}

    # Org-Limits prüfen (nur wenn Ressourcen erhöht werden)
    if "cpu_limit" in update_data or "ram_limit_mb" in update_data:
        org_result = await db.execute(select(Organization).where(Organization.id == org_id))
        org = org_result.scalar_one_or_none()
        if org is None:
            raise NotFoundError("Organisation", org_id)

        new_cpu = update_data.get("cpu_limit", server.cpu_limit)
        new_ram = update_data.get("ram_limit_mb", server.ram_limit_mb)
        # Nur bei Erhöhung: Org-Kontingent + Kapazität des Nodes
        await quota.check_resize(db, org, server, new_cpu, new_ram)

    # game_config ersetzt die Spalte vollständig — mit den namentlichen
    # Ausnahmen aus `services/mods.merge_game_config()`, wo auch begründet
    # steht, warum es genau diese und keine allgemeine Mischregel sind.
    if "game_config" in update_data and update_data["game_config"] is not None:
        alte_config: dict = {}
        if server.game_config:
            try:
                geparst = json.loads(server.game_config)
                if isinstance(geparst, dict):
                    alte_config = geparst
            except (ValueError, TypeError):
                # Defekte/Legacy-Daten: dann gibt es nichts zu bewahren.
                logger.warning(
                    "game_config fuer Server %s ist kein gueltiges JSON-Objekt", server_id
                )
        tpl = await get_effective_template(db, server.template_name, org_id)
        felder = {str(f.get("key")) for f in (tpl or {}).get("config_fields") or []}
        update_data["game_config"] = json.dumps(
            merge_game_config(alte_config, dict(update_data["game_config"]), felder)
        )

    # Domain-Änderung validieren
    if "domain" in update_data and update_data["domain"] is not None:
        resolved = validate_subdomain(update_data["domain"])
        if resolved is None:
            raise AppError("INVALID_DOMAIN", "Ungültige Subdomain", 400)
        # Prüfen ob vergeben (aber nicht vom eigenen Server)
        existing = await db.execute(
            select(Server).where(Server.domain == resolved, Server.id != server_id)
        )
        if existing.scalar_one_or_none() is not None:
            raise AppError("DOMAIN_TAKEN", f"Die Subdomain '{resolved}' ist bereits vergeben", 400)
        update_data["domain"] = resolved

    for field, value in update_data.items():
        setattr(server, field, value)

    await db.flush()
    await db.refresh(server)

    # Aktivität protokollieren mit Vorher/Nachher-Details
    details = {
        k: {"old": old_values.get(k), "new": getattr(server, k)}
        for k in tracked_fields
        if k in update_data and old_values.get(k) != getattr(server, k)
    }
    # M6: game_config kann Passwörter/Tokens enthalten — vor dem Loggen maskieren.
    if "game_config" in details:
        details["game_config"] = {
            "old": _redact_config(details["game_config"]["old"]),
            "new": _redact_config(details["game_config"]["new"]),
        }
    if details:
        await log_activity(
            db=db,
            user_id=user.id,
            action="server.update",
            target_type="server",
            target_id=server.id,
            target_name=server.name,
            org_id=org_id,
            details=details,
        )

    await db.commit()
    publish_server_event(server, "server.updated")
    return server


@router.delete("/{server_id}", status_code=204)
async def delete_server(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Server löschen."""
    await _check_perm_async(db, user, membership, "server.delete")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)

    # Liegt der Server auf einem gerade nicht erreichbaren Node, bliebe sein
    # Container dort unbemerkt weiterlaufen (und zählte nicht mehr zur Auslastung).
    if server.container_id and docker_url(server.node_id) is not None:
        from app.models.node import NODE_STATUS_ONLINE
        from app.services import nodes as nodes_service
        if (await nodes_service.node_for_server(db, server)).status != NODE_STATUS_ONLINE:
            raise AppError(
                "NODE_OFFLINE",
                "Der Node dieses Servers ist nicht erreichbar — Löschen erst möglich, wenn er wieder verbunden ist",
                503,
            )

    # Docker-Container entfernen
    if server.container_id:
        base_url = docker_url(server.node_id)
        volumes = await asyncio.to_thread(get_container_volume_mounts, server.container_id, base_url=base_url)
        removed = await asyncio.to_thread(remove_container, server.container_id, base_url=base_url)
        if not removed and await asyncio.to_thread(
            get_container_status, server.container_id, base_url=base_url
        ) != "not_found":
            # Sonst liefe der Container unverwaltet weiter.
            raise AppError("DELETE_FAILED", "Der Container ließ sich nicht entfernen — der Server bleibt bestehen", 502)
        logger.info("Container %s entfernt", server.container_id[:12])
        # Die Daten-Volumes blieben bisher für immer liegen. Sie werden wie die Reste
        # eines Umzugs vorgemerkt und nach der Schonfrist entfernt (cleanup_leftovers).
        from app.models.node import MigrationLeftover
        for name in volumes.values():
            if name.startswith((f"nexus-s{server.id}-", f"nexus-runner-{server.id}-")):
                db.add(MigrationLeftover(node_id=server.node_id, volume_name=name, server_id=server.id))

    # Backup-Dateien: Die Zeilen verschwinden per CASCADE, die Archive wären danach
    # in keiner Liste mehr sichtbar und nie wieder löschbar.
    from app.models.backup import Backup
    for file_path in (await db.execute(select(Backup.file_path).where(Backup.server_id == server.id))).scalars():
        try:
            os.remove(file_path)
        except OSError:
            pass

    # Servername für Logging holen
    server_name = server.name

    await db.delete(server)
    await db.flush()

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="server.delete",
        target_type="server",
        target_id=server_id,
        target_name=server_name,
        org_id=org_id,
    )
    await db.commit()
    publish_server_event(server, "server.deleted")


# Obergrenze für das Log-Ende per REST — mehr gehört in den Live-Stream
# (`WS /ws/logs/{container_id}`) oder ein Backup, nicht in eine JSON-Antwort.
MAX_LOG_TAIL = 2000


@router.get("/{server_id}/logs")
@api_key_access("lesen")
async def get_server_logs(
    org_id: int,
    server_id: int,
    tail: int = Query(200, ge=1, le=MAX_LOG_TAIL),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Letzte `tail` Log-Zeilen des Containers (mit Zeitstempel).

    REST-Gegenstück zum Live-Stream für Clients ohne WebSocket — insbesondere
    API-Schlüssel, die am WebSocket nicht gelten. Gleiche Berechtigung wie der
    Stream: `server.logs`.
    """
    await _check_perm_async(db, user, membership, "server.logs")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    if not server.container_id:
        return {"logs": "", "tail": tail}

    logs = await asyncio.to_thread(get_container_logs, server.container_id, tail, base_url=docker_url(server.node_id))
    return {"logs": logs, "tail": tail}


@router.get("/{server_id}/config")
async def get_server_config(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Liefert das Template-Schema + aktuelle Werte fuer den Konfig-Tab."""
    await _check_perm_async(db, user, membership, "server.view")
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    # Aktuelle gespeicherte Werte aus server.game_config (JSON-Text) parsen
    stored_values: dict = {}
    if server.game_config:
        try:
            parsed = json.loads(server.game_config)
            if isinstance(parsed, dict):
                stored_values = parsed
        except (ValueError, TypeError):
            # defekte/legacy Daten — leere Werte liefern, damit das UI nicht crasht
            logging.getLogger(__name__).warning(
                "game_config fuer Server %s ist kein gueltiges JSON-Objekt", server_id
            )

    # DB-first wie Erstellen und Neu-erstellen: Mit dem reinen YAML-Lader hatten
    # Server aus Org-Templates im Konfigurations-Tab keine Felder.
    template = await get_effective_template(db, server.template_name, org_id)
    if template is None:
        return {"fields": [], "values": stored_values, "template_name": server.template_name}

    # Felder aus template config_fields extrahieren
    fields = template.get("config_fields", [])

    # Felder, die einem gesetzten Modpack gehoeren und deshalb nicht ueber das
    # Formular geaendert werden duerfen. Serverseitig sind sie ohnehin
    # geschuetzt (siehe `update_server`); `locked` sorgt dafuer, dass das
    # Formular das auch **zeigt**, statt ein Feld anzubieten, dessen Eingabe
    # stillschweigend verworfen wuerde.
    gesperrt: dict[str, str] = {}
    if str(stored_values.get("TYPE") or "").upper() in MODPACK_TYPES:
        gesperrt = {
            "TYPE": "Wird vom gesetzten Modpack bestimmt.",
            "VERSION": "Wird vom gesetzten Modpack bestimmt.",
        }

    # Felder in das erwartete Format konvertieren
    converted_fields = []
    for f in fields:
        converted_fields.append({
            "id": f["key"],
            "key": f["key"],
            "label": f.get("label") or f["key"],
            "type": f.get("type") or "text",
            "default": f.get("default"),
            "options": f.get("options"),
            "group": f.get("group"),
            "help": f.get("help"),
            "validation": f.get("validation"),
            "locked": f["key"] in gesperrt,
            "locked_reason": gesperrt.get(f["key"]),
        })

    return {
        "fields": converted_fields,
        "values": stored_values,
        "template_name": server.template_name,
    }


_UPLOAD_ROOT = _FsPath(os.environ.get("NEXUS_UPLOAD_ROOT", "/home/backups/nexus-uploads"))
# Defensive: Root einmal beim Import anlegen, damit Werkzeuge die das
# Verzeichnis listen wollen (Backups, Audits) keinen FileNotFoundError
# bekommen, wenn noch kein Upload stattgefunden hat.
try:
    _UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
except OSError:
    # Permissions o.ä. — Upload-Endpoint wirft dann später eine klare
    # Fehlermeldung, statt hier den Modul-Import zu killen.
    pass
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_filename(name: str) -> str:
    base = _FsPath(name).name  # schuetzt vor path-traversal
    base = _SAFE_NAME_RE.sub("_", base)
    return base[:120] or "file"


@router.post("/{server_id}/uploads")
async def upload_server_file(
    org_id: int,
    server_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Upload-Endpoint fuer Datei-Uploads. Speichert unter
    /home/backups/nexus-uploads/{server_id}/<uuid>_<name>.
    Gibt {filename, path, url} zurueck — url ist der GET-Endpoint.
    """
    await _check_perm_async(db, user, membership, "server.edit")
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    safe_name = _sanitize_filename(file.filename or "upload.bin")
    uid = uuid.uuid4().hex[:10]
    stored = f"{uid}_{safe_name}"
    target_dir = _UPLOAD_ROOT / str(server_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / stored

    max_bytes = 100 * 1024 * 1024  # 100 MB
    # Kontingent je Server über alle Uploads — sonst füllen viele 100-MB-Dateien
    # die Platte unter /home/backups.
    quota = settings.upload_quota_mb_per_server * 1024 * 1024
    belegt = sum(p.stat().st_size for p in target_dir.iterdir() if p.is_file())
    written = 0
    with open(target, "wb") as fh:
        while chunk := await file.read(1024 * 1024):
            written += len(chunk)
            if written > max_bytes:
                fh.close()
                target.unlink(missing_ok=True)
                raise AppError("FILE_TOO_LARGE", "Datei ueberschreitet 100 MB", 413)
            if belegt + written > quota:
                fh.close()
                target.unlink(missing_ok=True)
                raise AppError(
                    "UPLOAD_QUOTA_EXCEEDED",
                    f"Upload-Kontingent dieses Servers ({settings.upload_quota_mb_per_server} MB) erschöpft",
                    413,
                )
            fh.write(chunk)

    return {
        "filename": stored,
        "original": safe_name,
        "size": written,
        "path": str(target),
        "url": f"/api/orgs/{org_id}/servers/{server_id}/uploads/{stored}",
    }


@router.get("/{server_id}/uploads/{filename}")
async def download_server_file(
    org_id: int,
    server_id: int,
    filename: str,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
):
    await _check_perm_async(db, user, membership, "server.view")
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    safe = _sanitize_filename(filename)
    target = _UPLOAD_ROOT / str(server_id) / safe
    if not target.exists():
        raise NotFoundError("Upload", filename)
    return FileResponse(target, filename=safe)


@router.post("/{server_id}/recreate", response_model=ServerResponse)
@api_key_access("aktionen")
async def recreate_server(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Container neu erstellen mit aktueller game_config (Volumes bleiben erhalten)."""
    await _check_perm_async(db, user, membership, "server.edit")

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)

    # Template laden — DB-first (ADR 0002), python_runner weiterhin YAML
    # (der Runner-Builder braucht YAML-Felder, die das DB-Shape nicht liefert)
    if server.template_name == "python_runner":
        template = get_template(server.template_name)
    else:
        template = await get_effective_template(db, server.template_name, server.org_id)
    if template is None:
        raise AppError(
            "TEMPLATE_NOT_FOUND",
            f"Template '{server.template_name}' nicht gefunden",
            400,
        )

    try:
        legacy_game_config = json.loads(server.game_config) if server.game_config else None
    except Exception:
        legacy_game_config = None
    if legacy_game_config:
        # Kopie statt In-Place-Update: das Original ist der Template-Cache
        # bzw. das ORM-JSON-Dict — Mutation würde die game_config dieses
        # Servers in andere Server/Sessions leaken.
        template = {
            **template,
            "environment": {
                **(template.get("environment") or {}),
                **{k: str(v) for k, v in legacy_game_config.items()},
            },
        }

    # Volume-Mounts des alten Containers sichern, BEVOR er entfernt wird —
    # der neue Container soll dieselben Named Volumes am selben Pfad mounten
    # (Altbestand nutzt das alte "<container>-data"-Namensschema; ohne Reuse
    # würde ein leeres Volume gemountet und der Save scheinbar verschwinden).
    existing_volumes: dict[str, str] = {}
    if server.container_id:
        try:
            existing_volumes = await asyncio.to_thread(get_container_volume_mounts, server.container_id, base_url=docker_url(server.node_id))
        except Exception as e:
            logger.warning("Volume-Mounts des alten Containers nicht lesbar: %s", e)

    # Erst sicherstellen, dass der neue Container überhaupt entstehen kann —
    # danach ist der alte weg.
    await _ensure_image(template, docker_url(server.node_id))

    # Alten Container entfernen — vorher sauber stoppen: remove(force) ist ein
    # SIGKILL, der Spielserver käme nicht mehr zum Speichern (Welt-Stand seit dem
    # letzten Autosave weg). Bei einem bereits gestoppten Container ist der Stopp
    # ein No-op.
    if server.container_id:
        try:
            timeout = STOP_TIMEOUT_GRACEFUL if await send_stop_command(db, server) else STOP_TIMEOUT
            await asyncio.to_thread(
                stop_container, server.container_id, base_url=docker_url(server.node_id), timeout=timeout
            )
            await asyncio.to_thread(remove_container, server.container_id, base_url=docker_url(server.node_id))
        except Exception as e:
            logger.warning("Alter Container konnte nicht entfernt werden: %s", e)

    # game_config + Ports aus DB lesen
    try:
        game_config = json.loads(server.game_config) if server.game_config else None
    except Exception:
        game_config = None
    try:
        previous_ports = json.loads(server.port_mappings) if server.port_mappings else None
    except Exception:
        previous_ports = None

    # Ports mit aktuellem Template-Layout abgleichen: behaltene Ports bleiben,
    # neue Template-Ports werden allokiert, entfallene verworfen (vorher wurde
    # das DB-Layout 1:1 wiederverwendet — Template-Port-Änderungen kamen bei
    # bestehenden Servern nie an, siehe Fall Satisfactory 1.0 / Server 34).
    all_servers_result = await db.execute(select(Server.node_id, Server.port_mappings))
    used_ports = find_used_ports([
        s for s in all_servers_result.all()
        if docker_url(s.node_id) == docker_url(server.node_id)
    ])
    allocated_ports = sync_allocated_ports(template, previous_ports, used_ports)
    if allocated_ports != previous_ports:
        logger.info(
            "Recreate Server %s: Port-Layout aktualisiert %s -> %s",
            server.id, previous_ports, allocated_ports,
        )
        server.port_mappings = json.dumps(allocated_ports)

    server.status = "creating"
    await db.flush()
    publish_server_event(server, "server.status")

    try:
        if server.template_name == "python_runner":
            # python_runner braucht eine andere Container-Config (command,
            # working_dir, stdin_open) und einen File-Sync vor dem Start —
            # die generische build_container_config aus services/traefik.py
            # passt hier nicht. Wir bauen die Config aus der Runner-Tabelle.
            from app.models.runner import RunnerConfig, RunnerEnv, RunnerFile
            from app.services.runner import (
                build_container_config as runner_build_container_config,
                sync_files_to_container,
            )

            cfg_res = await db.execute(
                select(RunnerConfig).where(RunnerConfig.server_id == server.id)
            )
            runner_cfg = cfg_res.scalar_one_or_none()
            if runner_cfg is None:
                raise AppError(
                    "RUNNER_CONFIG_MISSING",
                    "Runner-Konfiguration fehlt — Server beschädigt?",
                    500,
                )
            files_res = await db.execute(
                select(RunnerFile).where(RunnerFile.server_id == server.id).order_by(RunnerFile.id)
            )
            runner_files = list(files_res.scalars().all())
            envs_res = await db.execute(
                select(RunnerEnv).where(RunnerEnv.server_id == server.id).order_by(RunnerEnv.id)
            )
            runner_envs = list(envs_res.scalars().all())

            container_config = runner_build_container_config(
                template=template,
                server_id=server.id,
                server_name=server.name,
                domain=server.domain,
                config=runner_cfg,
                runner_envs=runner_envs,
                files=runner_files,
                cpu_limit=server.cpu_limit,
                ram_limit_mb=server.ram_limit_mb,
            )
            container_id = await asyncio.to_thread(create_container, container_config, base_url=docker_url(server.node_id))
            server.container_id = container_id
            server.status = "stopped"

            # Code in den frisch erzeugten Container syncen (put_archive
            # funktioniert auch im stopped state, siehe write_file_in_container)
            await asyncio.to_thread(sync_files_to_container, container_id, runner_files)

            started = await asyncio.to_thread(start_container, container_id, base_url=docker_url(server.node_id))
            if started:
                server.status = "running"
        else:
            container_config = build_container_config(
                template=template,
                server_name=f"s{server.id}-{server.name}",
                domain=server.domain,
                game_config=game_config,
                cpu_limit=server.cpu_limit,
                ram_limit_mb=server.ram_limit_mb,
                allocated_ports=allocated_ports,
                existing_volumes=existing_volumes,
            )
            container_id = await asyncio.to_thread(create_container, container_config, base_url=docker_url(server.node_id))
            server.container_id = container_id
            server.status = "stopped"

            # Palworld: compile-settings.sh patchen BEVOR der Container startet,
            # sonst ueberschreibt das Image-Script die im Volume persistierte INI
            # aus den ENV-Variablen (siehe Bug "Palworld ENV-Recreate").
            if server.template_name == "palworld":
                try:
                    from app.api.palworld import patch_compile_script_by_id, write_ini_from_config_by_id
                    patched = await asyncio.to_thread(patch_compile_script_by_id, container_id, base_url=docker_url(server.node_id))
                    logger.info("Palworld compile-script Patch nach Recreate: %s", patched)
                    # Da das Script jetzt ein No-Op ist, erzeugt das Image die INI
                    # nicht mehr selbst — ohne eigenen Write bliebe sie leer und
                    # RCON (Console/Spielerliste) waere deaktiviert.
                    written = await asyncio.to_thread(write_ini_from_config_by_id, container_id, game_config, base_url=docker_url(server.node_id))
                    logger.info("Palworld INI-Write nach Recreate: %s", written)
                except Exception as e:
                    logger.warning("Palworld compile-script Patch/INI-Write fehlgeschlagen: %s", e)

            started = await asyncio.to_thread(start_container, container_id, base_url=docker_url(server.node_id))
            if started:
                server.status = "running"
    except Exception as e:
        logger.error("Recreate-Fehler für Server %s: %s", server.id, e)
        server.status = "error"

    await log_activity(db, user.id, "server.recreate", "server", server.id, server.name, org_id)
    await db.commit()
    await db.refresh(server)
    publish_server_event(server, "server.updated")
    return server


_TRANSITION = {"start": "starting", "stop": "stopping", "restart": "restarting"}


async def _run_server_action(db: AsyncSession, server: Server, action: str) -> None:
    """Zwischenzustand sofort melden, dann Docker; Endstatus steht danach in `server.status`."""
    try:
        base_url = docker_url(server.node_id)
        # Vor dem Zwischenzustand: der Stopp-Befehl geht nur an einen laufenden Server.
        graceful = action != "start" and await send_stop_command(db, server)
        server.status = _TRANSITION[action]
        # Committen, bevor gemeldet wird: wer daraufhin nachlädt, soll ihn auch lesen.
        await db.commit()
        publish_server_event(server, "server.status")

        timeout = STOP_TIMEOUT_GRACEFUL if graceful else STOP_TIMEOUT
        if action == "start":
            success = await asyncio.to_thread(start_container, server.container_id, base_url=base_url)
        elif action == "stop":
            success = await asyncio.to_thread(stop_container, server.container_id, base_url=base_url, timeout=timeout)
        else:
            success = await asyncio.to_thread(
                restart_container, server.container_id, base_url=base_url, timeout=timeout
            )

        if not success:
            logger.warning("Docker-Aktion '%s' fehlgeschlagen für Container %s", action, server.container_id[:12])
            server.status = "error"
        elif action == "stop":
            server.status = "stopped"
        else:
            # Mit Healthcheck „starting“, bis der Wächter `healthy` sieht.
            server.status = await asyncio.to_thread(get_panel_status, server.container_id, base_url=base_url) or "running"
    except Exception as e:
        logger.error("Docker-Fehler bei Aktion '%s' für Server %s: %s", action, server.id, e)
        server.status = "error"


@router.post("/{server_id}/action", response_model=ServerResponse)
@api_key_access("aktionen")
async def server_action(
    org_id: int,
    server_id: int,
    data: ServerAction,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Server-Aktion ausführen (start, stop, restart)."""
    perm_map = {"start": "server.start", "stop": "server.stop", "restart": "server.restart"}
    permission = perm_map.get(data.action)
    if permission is None:
        raise AppError("VALIDATION_ERROR", f"Ungültige Aktion: {data.action}", 400)

    await _check_perm_async(db, user, membership, permission)

    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)

    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen zugeordneten Container", 400)
    if server.id in actions_in_flight:
        raise AppError("SERVER_BUSY", "Für diesen Server läuft bereits eine Aktion", 409)
    if server.status == "unreachable":
        # Der Docker-Aufruf liefe sonst bis zum Timeout ins Leere und hinterließe „error“.
        raise AppError("NODE_UNREACHABLE", "Der Node des Servers ist nicht erreichbar", 409)

    actions_in_flight.add(server.id)
    try:
        await _run_server_action(db, server, data.action)
        await db.commit()  # Endstatus festschreiben, solange Wächter und Abgleich noch draußen bleiben
    finally:
        # Auch bei Abbruch: sonst bliebe der Server für Wächter und Abgleich gesperrt.
        actions_in_flight.discard(server.id)
    success = server.status != "error"

    await log_activity(db, user.id, f"server.{data.action}", "server", server.id, server.name, org_id)

    # Die Zuständigen informieren. Nur bei Erfolg: eine gescheiterte Aktion hat
    # den Serverzustand nicht verändert, und der Fehler steht dem Auslöser
    # ohnehin in der Antwort. Ob der Auslöser selbst eine Meldung bekommt,
    # entscheidet sein Profilschalter `ntfy_own_actions`.
    if success:
        await notify_org_members(
            db,
            server,
            type="server_action",
            title=_ACTION_TITLES[data.action],
            message=f"„{server.name}“ — ausgelöst von {user.username} über das Panel.",
            actor_user_id=user.id,
            extra_data={"action": data.action},
        )

    await db.commit()
    await db.refresh(server)
    publish_server_event(server, "server.status")
    return server


# ---------------------------------------------------------------------------
# Server-Transfer (an andere Organisation)
# ---------------------------------------------------------------------------


class ServerTransferRequest(BaseModel):
    """Request-Schema für Server-Transfer."""
    target_org_id: int = Field(..., gt=0, description="ID der Ziel-Organisation (muss > 0 sein)")


@router.post("/{server_id}/transfer", response_model=ServerResponse)
async def transfer_server(
    org_id: int,
    server_id: int,
    data: ServerTransferRequest,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Server an andere Organisation übertragen.

    Request body: {"target_org_id": <id>}
    """
    # Transfer Permission prüfen (Owner/Admin inquellen Org)
    await _check_perm_async(db, user, membership, "server.edit")

    # Source Server holen
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)

    # Ziel-Org ID aus validiertem Schema verwenden
    target_org_id = data.target_org_id

    # Validierung: Nicht in gleiche Org transferieren
    if target_org_id == org_id:
        raise AppError("VALIDATION_ERROR", "Ziel-Org muss verschieden von Quell-Org sein", 400)

    # Ziel-Org holen
    target_org_result = await db.execute(
        select(Organization).where(Organization.id == target_org_id)
    )
    target_org = target_org_result.scalar_one_or_none()
    if target_org is None:
        raise AppError("NOT_FOUND", "Ziel-Org nicht gefunden", 404)

    # Permission im Ziel prüfen (muss Owner/Admin sein)
    membership_result = await db.execute(
        select(OrgMembership)
        .where(OrgMembership.user_id == user.id, OrgMembership.org_id == target_org_id)
    )
    target_membership = membership_result.scalar_one_or_none()
    if target_membership is None:
        raise AppError("FORBIDDEN", "Keine Berechtigung in Ziel-Org", 403)

    target_role = OrgRole(target_membership.legacy_role) if target_membership.legacy_role in OrgRole.__members__.values() else None
    if not has_permission(GlobalRole(user.global_role), target_role, "server.create"):
        raise AppError("FORBIDDEN", "Keine Berechtigung Server in Ziel-Org zu erstellen", 403)

    # Ressourcen-Limits im Ziel prüfen
    await quota.check_org_limits(
        db, target_org, server.cpu_limit, server.ram_limit_mb,
        label="der Ziel-Org", count_label=" in Ziel-Org",
    )
    # Multi-Node: Die Ziel-Org muss die Region nutzen dürfen, in der der Server
    # liegt. Sonst erst in eine für beide erlaubte Region umziehen.
    from app.models.node import Region
    from app.services import nodes as nodes_service
    _node = await nodes_service.node_for_server(db, server)
    _region = (await db.execute(select(Region).where(Region.id == _node.region_id))).scalar_one()
    if _region.id not in await nodes_service.allowed_region_ids(db, target_org_id):
        raise AppError(
            "REGION_NOT_ALLOWED",
            f"Die Ziel-Org darf die Region '{_region.name}' nicht nutzen. Den Server zuerst in eine "
            "Region umziehen, die für beide Organisationen freigegeben ist.",
            403,
        )

    # Quell-Org ID speichern VOR dem Umzug
    old_org_id = server.org_id

    # Quell-Org laden (für Benachrichtigung)
    source_org_result = await db.execute(
        select(Organization).where(Organization.id == old_org_id)
    )
    source_org = source_org_result.scalar_one_or_none()
    source_org_name = source_org.name if source_org else f"Org-{old_org_id}"

    # Ein Org-eigenes Template gibt es in der Ziel-Org nicht — der Server ließe
    # sich dort nie wieder neu erstellen.
    if server.template_name != "python_runner" and await get_effective_template(
        db, server.template_name, target_org_id
    ) is None:
        raise AppError(
            "TEMPLATE_NOT_FOUND",
            f"Das Template '{server.template_name}' gibt es in der Ziel-Org nicht. "
            "Dort zuerst importieren (Templates → Export/Import).",
            400,
        )

    server.org_id = target_org_id
    # Backups und Zeitpläne ziehen mit: Ihre Endpunkte prüfen org_id, sonst wären
    # sie in der neuen Org sichtbar, aber weder wiederherstellbar noch löschbar.
    from sqlalchemy import update as _update
    from app.models.backup import Backup as _Backup
    from app.models.schedule import Schedule as _Schedule
    await db.execute(_update(_Backup).where(_Backup.server_id == server.id).values(org_id=target_org_id))
    await db.execute(_update(_Schedule).where(_Schedule.server_id == server.id).values(org_id=target_org_id))

    await db.flush()
    await db.refresh(server)

    # Benachrichtigung für den Owner der Ziel-Org.
    #
    # Vorher stand hier `OrgMembership.is_owner == True`. `is_owner` ist seit
    # dem Rollen-Umbau nur noch eine Python-Property, keine Spalte — der
    # Ausdruck ergibt den Wert `False`, die Abfrage lief also als `WHERE false`
    # und fand nie jemanden. Die Benachrichtigung wurde stillschweigend nie
    # erzeugt. `get_org_owner_user_id` joint korrekt über die Rolle.
    owner_user_id = await get_org_owner_user_id(db, target_org_id)

    if owner_user_id is not None:
        await create_notification(
            db,
            user_id=owner_user_id,
            type="server_transfer",
            title="Neuer Server in Ihrer Organisation",
            message=(
                f"Der Server '{server.name}' wurde an Ihre Organisation übertragen. "
                f"Dieser belegt aktuell {server.cpu_limit} CPU-Kerne und {server.ram_limit_mb} MB RAM."
            ),
            data={
                "server_id": server.id,
                "server_name": server.name,
                # Ziel-Org: ohne sie lässt sich die Serverroute
                # `/servers/{org}/{server}` im Frontend nicht bauen.
                "org_id": target_org_id,
                "source_org_id": old_org_id,
                "source_org_name": source_org_name,
                "cpu": server.cpu_limit,
                "ram_mb": server.ram_limit_mb,
            },
        )
    else:
        logger.warning(
            "Ziel-Org %d hat keinen Owner — Server-Transfer ohne Benachrichtigung",
            target_org_id,
        )

    # Activity Log
    await log_activity(db, user.id, "server.transfer", "server", server.id, server.name, target_org_id)

    await db.commit()
    await db.refresh(server)
    # Die alte Org sieht ihn verschwinden, die neue erscheinen.
    publish_server_event(server, "server.deleted", org_id=old_org_id)
    publish_server_event(server, "server.created")
    return server


# ---------------------------------------------------------------------------
# Server-Umzug (anderer Node / andere Region, gleiche Org)
# ---------------------------------------------------------------------------


class ServerMigrateRequest(BaseModel):
    region_id: int = Field(..., gt=0, description="Zielregion (muss für die Org freigegeben sein)")


@router.post("/{server_id}/migrate", response_model=ServerResponse, status_code=202)
async def migrate_server(
    org_id: int,
    server_id: int,
    data: ServerMigrateRequest,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> Server:
    """Server in eine andere Region umziehen. Läuft im Hintergrund; der Server
    ist währenddessen aus. Fortschritt kommt als `server.migration`-Ereignis."""
    await _check_perm_async(db, user, membership, "server.edit")

    result = await db.execute(select(Server).where(Server.id == server_id, Server.org_id == org_id))
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    _ensure_not_migrating(server)
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)
    if server.template_name == "python_runner":
        raise AppError("RUNNER_LOCAL_ONLY", "Python-Runner laufen nur in der Region des Masters", 400)

    org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
    from app.services import nodes as nodes_service
    from app.services.migration import STATUS_MIGRATING, run_migration
    from app.models.node import NODE_STATUS_ONLINE, Region

    source_node = await nodes_service.node_for_server(db, server)
    if source_node.status != NODE_STATUS_ONLINE:
        raise AppError("NODE_OFFLINE", "Der aktuelle Node des Servers ist nicht erreichbar", 503)
    # Org-Kontingent bleibt gleich (derselbe Server); geprüft werden
    # Regionsfreigabe und freie Kapazität am Ziel — nie der eigene Node.
    target_node = await quota.check_placement(
        db, org, server.cpu_limit, server.ram_limit_mb,
        region_id=data.region_id, exclude_server_id=server.id, exclude_node_id=source_node.id,
        skip_org_limits=True,
    )

    # Atomar sperren: Zwei parallele Anfragen dürfen nicht beide einen Umzug
    # starten (sonst entstehen zwei Ziel-Container und widersprüchlicher Stand).
    from sqlalchemy import update as _update
    locked = await db.execute(
        _update(Server)
        .where(Server.id == server.id, Server.status != STATUS_MIGRATING)
        .values(status=STATUS_MIGRATING)
    )
    if locked.rowcount != 1:
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)
    target_region = (await db.execute(select(Region).where(Region.id == target_node.region_id))).scalar_one()
    await log_activity(
        db, user.id, "server.migrate_start", "server", server.id, server.name, org_id,
        details={"to_region": target_region.name},
    )
    await db.commit()
    await db.refresh(server)

    task = asyncio.create_task(run_migration(server.id, target_node.id, user.id))
    _migration_tasks.add(task)
    task.add_done_callback(_migration_tasks.discard)
    return server


# Referenzen halten — sonst kann der Garbage Collector laufende Tasks einsammeln.
_migration_tasks: set[asyncio.Task] = set()


@router.get("/{server_id}/location")
async def server_location(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Wo der Server läuft — Region und die Adresse, unter der Spieler ihn erreichen.

    Bewusst ohne Node-Namen, Node-ID oder Tunnel-Adresse. `connect_host` ist
    None, solange der Server am Master liegt (dann gilt die Panel-Adresse).
    """
    server = (
        await db.execute(select(Server).where(Server.id == server_id, Server.org_id == org_id))
    ).scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    from app.models.node import Region
    from app.services import nodes as nodes_service

    node = await nodes_service.node_for_server(db, server)
    region = (await db.execute(select(Region).where(Region.id == node.region_id))).scalar_one()
    return {
        "region_id": region.id,
        "region_name": region.name,
        "connect_host": None if node.is_local else node.public_host,
        "is_master": node.is_local,
    }


@router.get("/{server_id}/migration")
async def migration_progress(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Stand eines laufenden Umzugs (für eine mitten im Umzug geladene Seite).

    `active` ist False, wenn gerade kein Umzug läuft.
    """
    server = (
        await db.execute(select(Server).where(Server.id == server_id, Server.org_id == org_id))
    ).scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    from app.services.migration import get_progress

    progress = get_progress(server.id)
    if server.status != "migrating" or progress is None:
        return {"active": server.status == "migrating", "step": None, "percent": 0}
    return {"active": True, **progress}
