"""API-Endpoints für den python_runner-Template.

Routen:
    POST   /api/orgs/{org_id}/runners                                  Runner anlegen
    GET    /api/orgs/{org_id}/servers/{server_id}/runner/files
    POST   /api/orgs/{org_id}/servers/{server_id}/runner/files
    PUT    /api/orgs/{org_id}/servers/{server_id}/runner/files/{id}
    DELETE /api/orgs/{org_id}/servers/{server_id}/runner/files/{id}
    GET    /api/orgs/{org_id}/servers/{server_id}/runner/env?reveal=0|1
    PUT    /api/orgs/{org_id}/servers/{server_id}/runner/env
    GET    /api/orgs/{org_id}/servers/{server_id}/runner/config
    PUT    /api/orgs/{org_id}/servers/{server_id}/runner/config
    POST   /api/orgs/{org_id}/servers/{server_id}/runner/apply
    POST   /api/orgs/{org_id}/servers/{server_id}/runner/apply-restart

Berechtigungen werden über _check_perm_async (siehe api/containers.py) geprüft —
Wiederverwendung der server.* Permissions, damit Runner nicht eigene Rollen-
Konfiguration brauchen.
"""

import asyncio
import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.api.containers import _check_perm_async
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, NotFoundError
from app.models.base import get_db
from app.models.organization import OrgMembership, Organization
from app.models.runner import RunnerConfig, RunnerEnv, RunnerFile
from app.models.server import Server
from app.models.user import User
from app.schemas.runner import (
    ApplyResponse,
    RunnerConfigResponse,
    RunnerConfigUpdate,
    RunnerCreate,
    RunnerEnvItem,
    RunnerEnvReplace,
    RunnerEnvResponse,
    RunnerFileCreate,
    RunnerFileResponse,
    RunnerFileUpdate,
)
from app.services.docker import (
    create_container,
    restart_container,
    start_container,
)
from app.services.runner import (
    APP_DIR,
    build_container_config,
    build_subdomain,
    cleanup_disabled_files,
    generate_subdomain_token,
    is_valid_filename,
    sync_files_to_container,
)
from app.services.templates import get_template
from app.services import quota

logger = logging.getLogger(__name__)

# Eigener Router-Prefix — kein Konflikt mit /api/orgs/{org_id}/servers
runner_create_router = APIRouter(prefix="/api/orgs/{org_id}/runners", tags=["Runner"])
runner_router = APIRouter(prefix="/api/orgs/{org_id}/servers/{server_id}/runner", tags=["Runner"])

SECRET_MASK = "••••••"
TEMPLATE_SLUG = "python_runner"


# ────────────────── Helfer ──────────────────

async def _load_runner_server(db: AsyncSession, org_id: int, server_id: int) -> Server:
    """Server laden und prüfen, dass er zur Org gehört + python_runner-Template hat."""
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    if server.template_name != TEMPLATE_SLUG:
        raise AppError(
            "WRONG_TEMPLATE",
            "Diese Endpoints sind nur für python_runner-Server verfügbar",
            400,
        )
    return server


async def _load_config(db: AsyncSession, server_id: int) -> RunnerConfig:
    result = await db.execute(select(RunnerConfig).where(RunnerConfig.server_id == server_id))
    config = result.scalar_one_or_none()
    if config is None:
        raise AppError("CONFIG_MISSING", "Runner-Konfiguration fehlt — Server beschädigt?", 500)
    return config


async def _load_files(db: AsyncSession, server_id: int) -> list[RunnerFile]:
    result = await db.execute(
        select(RunnerFile).where(RunnerFile.server_id == server_id).order_by(RunnerFile.id)
    )
    return list(result.scalars().all())


async def _load_envs(db: AsyncSession, server_id: int) -> list[RunnerEnv]:
    result = await db.execute(
        select(RunnerEnv).where(RunnerEnv.server_id == server_id).order_by(RunnerEnv.id)
    )
    return list(result.scalars().all())


def _config_to_response(server: Server, config: RunnerConfig) -> RunnerConfigResponse:
    return RunnerConfigResponse(
        server_id=server.id,
        entrypoint=config.entrypoint,
        run_mode=config.run_mode,
        auto_restart=config.auto_restart,
        webhook_port=config.webhook_port,
        pip_install=config.pip_install,
        webhook_subdomain_token=config.webhook_subdomain_token,
        webhook_url=f"https://{server.domain}" if server.domain else "",
    )


# ────────────────── CREATE ──────────────────

@runner_create_router.post("", response_model=RunnerConfigResponse, status_code=201)
async def create_runner(
    org_id: int,
    data: RunnerCreate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> RunnerConfigResponse:
    """Python-Runner anlegen.

    Erzeugt:
    1. Server-Eintrag mit template_name=python_runner und Subdomain `<token>.<servicename>.<base-domain>`
    2. RunnerConfig mit dem Token und den User-Defaults
    3. Docker-Container (gestartet)

    Im Anschluss kann der User Dateien (POST /files), ENV (PUT /env) pflegen
    und den Container per /apply-restart neu starten.
    """
    await _check_perm_async(db, user, membership, "server.create")

    # Org & Limits
    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)

    # Runner hängen am Traefik des Masters — sie laufen immer auf dem lokalen
    # Node, auch wenn in dessen Region noch Slaves stehen.
    from app.models.node import Region
    from app.services import nodes as nodes_service

    await quota.check_org_limits(db, org, data.cpu_limit, data.ram_limit_mb)
    target_node = await nodes_service.get_local_node(db) or await nodes_service.ensure_local_node(db)
    local_region = (await db.execute(select(Region).where(Region.id == target_node.region_id))).scalar_one()
    if data.region_id is not None and data.region_id != local_region.id:
        raise AppError("RUNNER_LOCAL_ONLY", "Python-Runner laufen nur in der Region des Masters", 400)
    await quota.check_region_allowed(db, org, local_region)
    if not await quota.node_has_room(db, target_node, data.cpu_limit, data.ram_limit_mb):
        raise AppError("NODE_CAPACITY", "Der Master hat dafür keine freie Kapazität", 400)

    template = get_template(TEMPLATE_SLUG)
    if template is None:
        raise AppError("TEMPLATE_NOT_FOUND", "python_runner-Template nicht gefunden", 500)

    # Subdomain mit kollisionsfreiem Token
    domain: str | None = None
    token = ""
    for _ in range(10):
        token = generate_subdomain_token()
        candidate = build_subdomain(data.name, token)
        existing = await db.execute(select(Server).where(Server.domain == candidate))
        if existing.scalar_one_or_none() is None:
            domain = candidate
            break
    if domain is None:
        raise AppError("DOMAIN_ERROR", "Konnte keine freie Subdomain generieren", 500)

    # Server-Datensatz
    server = Server(
        org_id=org_id,
        name=data.name,
        template_name=TEMPLATE_SLUG,
        node_id=target_node.id,
        cpu_limit=data.cpu_limit,
        ram_limit_mb=data.ram_limit_mb,
        domain=domain,
        port_mappings=None,  # Runner nutzt nur Traefik-internes Routing
        game_config=None,
        status="creating",
    )
    db.add(server)
    await db.flush()
    await db.refresh(server)

    # RunnerConfig
    config = RunnerConfig(
        server_id=server.id,
        entrypoint=data.entrypoint,
        run_mode=data.run_mode,
        auto_restart=data.auto_restart,
        webhook_port=data.webhook_port,
        pip_install=data.pip_install,
        webhook_subdomain_token=token,
    )
    db.add(config)
    await db.flush()

    # Container erzeugen (ohne Code — der wird per /files gepflegt und per /apply gepushed)
    try:
        container_config = build_container_config(
            template=template,
            server_id=server.id,
            server_name=server.name,
            domain=domain,
            config=config,
            runner_envs=[],
            files=[],
            cpu_limit=data.cpu_limit,
            ram_limit_mb=data.ram_limit_mb,
        )
        container_id = await asyncio.to_thread(create_container, container_config)
        server.container_id = container_id
        server.status = "stopped"
        # Nicht direkt starten — ohne Entrypoint-Datei würde der Container sofort
        # crashen. Der User legt erst Code an und ruft dann /apply-restart auf.
    except Exception as e:
        logger.error("Runner-Erstellung fehlgeschlagen für Server %s: %s", server.id, e)
        server.status = "error"

    await log_activity(
        db=db,
        user_id=user.id,
        action="runner.create",
        target_type="server",
        target_id=server.id,
        target_name=server.name,
        org_id=org_id,
        details={"name": server.name, "domain": domain, "status": server.status},
    )
    await db.commit()
    await db.refresh(server)
    await db.refresh(config)
    from app.services.event_topics import publish_server_event
    publish_server_event(server, "server.created")
    return _config_to_response(server, config)


# ────────────────── FILES ──────────────────

@runner_router.get("/files", response_model=list[RunnerFileResponse])
async def list_files(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[RunnerFile]:
    await _check_perm_async(db, user, membership, "server.view")
    await _load_runner_server(db, org_id, server_id)
    return await _load_files(db, server_id)


@runner_router.post("/files", response_model=RunnerFileResponse, status_code=201)
async def create_file(
    org_id: int,
    server_id: int,
    data: RunnerFileCreate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> RunnerFile:
    await _check_perm_async(db, user, membership, "server.edit")
    await _load_runner_server(db, org_id, server_id)
    if not is_valid_filename(data.name):
        raise AppError("INVALID_FILENAME", f"Ungültiger Dateiname: {data.name!r}", 400)

    # Duplikat-Check (UniqueConstraint hilft, aber sauberere Fehlermeldung hier)
    existing = await db.execute(
        select(RunnerFile).where(RunnerFile.server_id == server_id, RunnerFile.name == data.name)
    )
    if existing.scalar_one_or_none() is not None:
        raise AppError("FILE_EXISTS", f"Datei '{data.name}' existiert bereits", 400)

    f = RunnerFile(server_id=server_id, name=data.name, content=data.content, enabled=data.enabled)
    db.add(f)
    await db.flush()
    await db.refresh(f)
    return f


@runner_router.put("/files/{file_id}", response_model=RunnerFileResponse)
async def update_file(
    org_id: int,
    server_id: int,
    file_id: int,
    data: RunnerFileUpdate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> RunnerFile:
    await _check_perm_async(db, user, membership, "server.edit")
    await _load_runner_server(db, org_id, server_id)

    result = await db.execute(
        select(RunnerFile).where(RunnerFile.id == file_id, RunnerFile.server_id == server_id)
    )
    f = result.scalar_one_or_none()
    if f is None:
        raise NotFoundError("Datei", file_id)

    if data.name is not None and data.name != f.name:
        if not is_valid_filename(data.name):
            raise AppError("INVALID_FILENAME", f"Ungültiger Dateiname: {data.name!r}", 400)
        dup = await db.execute(
            select(RunnerFile).where(
                RunnerFile.server_id == server_id,
                RunnerFile.name == data.name,
                RunnerFile.id != file_id,
            )
        )
        if dup.scalar_one_or_none() is not None:
            raise AppError("FILE_EXISTS", f"Datei '{data.name}' existiert bereits", 400)
        f.name = data.name
    if data.content is not None:
        f.content = data.content
    if data.enabled is not None:
        f.enabled = data.enabled

    await db.flush()
    await db.refresh(f)
    return f


@runner_router.delete("/files/{file_id}", status_code=204)
async def delete_file(
    org_id: int,
    server_id: int,
    file_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> None:
    await _check_perm_async(db, user, membership, "server.edit")
    await _load_runner_server(db, org_id, server_id)

    result = await db.execute(
        select(RunnerFile).where(RunnerFile.id == file_id, RunnerFile.server_id == server_id)
    )
    f = result.scalar_one_or_none()
    if f is None:
        raise NotFoundError("Datei", file_id)
    await db.delete(f)
    await db.flush()


# ────────────────── ENV ──────────────────

def _mask_env(envs: list[RunnerEnv], reveal: bool) -> list[RunnerEnvResponse]:
    out: list[RunnerEnvResponse] = []
    for e in envs:
        value = e.value if (reveal or not e.is_secret) else SECRET_MASK
        out.append(RunnerEnvResponse(id=e.id, key=e.key, value=value, is_secret=e.is_secret))
    return out


@runner_router.get("/env", response_model=list[RunnerEnvResponse])
async def list_env(
    org_id: int,
    server_id: int,
    reveal: bool = Query(default=False, description="Secrets im Klartext zurückgeben"),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[RunnerEnvResponse]:
    # reveal=true erfordert höhere Berechtigung (server.edit) — sonst nur view
    await _check_perm_async(db, user, membership, "server.edit" if reveal else "server.view")
    await _load_runner_server(db, org_id, server_id)
    envs = await _load_envs(db, server_id)
    return _mask_env(envs, reveal)


@runner_router.put("/env", response_model=list[RunnerEnvResponse])
async def replace_env(
    org_id: int,
    server_id: int,
    data: RunnerEnvReplace,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[RunnerEnvResponse]:
    """Voll-Replace aller ENVs.

    Vereinfacht das Frontend (eine PUT-Aktion statt N Einzelaufrufe). Bei
    is_secret=True und value=SECRET_MASK behalten wir den alten Wert bei —
    so kann das Frontend die maskierte Liste zurücksenden, ohne Secrets
    versehentlich zu überschreiben.
    """
    await _check_perm_async(db, user, membership, "server.edit")
    await _load_runner_server(db, org_id, server_id)

    # Alte Werte für Mask-Erhalt
    old_envs = await _load_envs(db, server_id)
    old_by_key = {e.key: e for e in old_envs}

    # Duplikat-Keys im Request abfangen
    seen: set[str] = set()
    for item in data.items:
        if item.key in seen:
            raise AppError("DUPLICATE_KEY", f"Schlüssel '{item.key}' mehrfach angegeben", 400)
        seen.add(item.key)

    # Alte löschen, neue anlegen (in einer Transaktion via flush)
    for e in old_envs:
        await db.delete(e)
    await db.flush()

    new_envs: list[RunnerEnv] = []
    for item in data.items:
        value = item.value
        if item.is_secret and value == SECRET_MASK and item.key in old_by_key:
            value = old_by_key[item.key].value  # alten Wert behalten
        e = RunnerEnv(server_id=server_id, key=item.key, value=value, is_secret=item.is_secret)
        db.add(e)
        new_envs.append(e)
    await db.flush()
    for e in new_envs:
        await db.refresh(e)
    return _mask_env(new_envs, reveal=False)


# ────────────────── CONFIG ──────────────────

@runner_router.get("/config", response_model=RunnerConfigResponse)
async def get_config(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> RunnerConfigResponse:
    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_runner_server(db, org_id, server_id)
    config = await _load_config(db, server_id)
    return _config_to_response(server, config)


@runner_router.put("/config", response_model=RunnerConfigResponse)
async def update_config(
    org_id: int,
    server_id: int,
    data: RunnerConfigUpdate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> RunnerConfigResponse:
    """Konfiguration aktualisieren.

    HINWEIS: Eine Änderung an webhook_port erfordert einen Container-Recreate
    (Traefik-Label wird sonst nicht aktualisiert). Aktuell akzeptieren wir
    die Änderung und merken sie vor; der Effekt tritt erst nach dem nächsten
    Apply-Restart ein. TODO: Recreate-Trigger einbauen.
    """
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_runner_server(db, org_id, server_id)
    config = await _load_config(db, server_id)

    if data.entrypoint is not None:
        if not is_valid_filename(data.entrypoint):
            raise AppError("INVALID_FILENAME", f"Ungültiger Entrypoint: {data.entrypoint!r}", 400)
        config.entrypoint = data.entrypoint
    if data.run_mode is not None:
        config.run_mode = data.run_mode
    if data.auto_restart is not None:
        config.auto_restart = data.auto_restart
    if data.webhook_port is not None:
        config.webhook_port = data.webhook_port
    if data.pip_install is not None:
        config.pip_install = data.pip_install

    await db.flush()
    await db.refresh(config)
    return _config_to_response(server, config)


# ────────────────── APPLY ──────────────────

async def _apply_impl(
    db: AsyncSession,
    server: Server,
    *,
    restart: bool,
) -> ApplyResponse:
    """Gemeinsame Logik für /apply und /apply-restart."""
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat noch keinen Container", 400)

    files = await _load_files(db, server.id)
    written, errors = await asyncio.to_thread(sync_files_to_container, server.container_id, files)
    removed = await asyncio.to_thread(cleanup_disabled_files, server.container_id, files)

    restarted = False
    if restart:
        # Falls Container nicht läuft: einfach starten. Sonst restart.
        if server.status in ("running", "starting"):
            restarted = await asyncio.to_thread(restart_container, server.container_id)
        else:
            restarted = await asyncio.to_thread(start_container, server.container_id)
            if restarted:
                server.status = "running"
        await db.flush()

    return ApplyResponse(written=written, removed=removed, errors=errors, restarted=restarted)


@runner_router.post("/apply", response_model=ApplyResponse)
async def apply_runner(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> ApplyResponse:
    """Code-Dateien in den Container syncen — KEIN Restart.

    Schreibt aktivierte Dateien nach /app/, entfernt deaktivierte. Der
    laufende Python-Prozess bemerkt die Änderungen erst beim nächsten Start.
    """
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_runner_server(db, org_id, server_id)
    return await _apply_impl(db, server, restart=False)


@runner_router.post("/apply-restart", response_model=ApplyResponse)
async def apply_and_restart(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> ApplyResponse:
    """Apply + Container-Restart."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_runner_server(db, org_id, server_id)
    return await _apply_impl(db, server, restart=True)
