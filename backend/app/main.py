"""FastAPI-Anwendung — Einstiegspunkt für NexusPanel Backend."""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

import asyncio
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.logging_config import setup_logging, LoggingMiddleware
from app.models.base import async_session_factory, get_sync_engine  # noqa: F401 - backward compatibility
from app.models.base import get_async_session_factory
from app.schemas.common import HealthResponse, ReadyResponse
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.csp import CSPMiddleware
from app.middleware.body_limit import BodySizeLimitMiddleware
from app.services.docker import get_docker_client


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup/Shutdown-Events."""
    # Tabellen erstellen falls sie nicht existieren
    from app.models import Base  # noqa: F401 — alle Modelle importieren

    from app.core.db_migrate import run_startup_migrations

    # Sync-Engine für create_all verwenden
    from sqlalchemy import create_engine
    sync_engine = get_sync_engine()

    # === Schema-Reset für neues Rollensystem (April 2026) ===
    # Wenn alte Spalten (is_owner / legacy_role) noch existieren, werden die
    # Org-Rollen-Tabellen samt Memberships verworfen. Daten sind non-prod.
    from app.core.db_migrate import _column_exists_sync
    with sync_engine.begin() as conn:
        if _column_exists_sync(conn, "org_memberships", "is_owner"):
            print("[role_refactor] Altes Rollenschema erkannt — Reset wird durchgeführt.")
            for tbl in ("org_role_audit", "org_role_permissions", "org_memberships", "org_roles"):
                conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
            print("[role_refactor] Alte Tabellen entfernt.")

    Base.metadata.create_all(sync_engine)
    # Sync-Engine für Migrationen verwenden
    with sync_engine.begin() as conn:
        applied = run_startup_migrations(conn)
        if applied:
            print(f"[db_migrate] Spalten hinzugefuegt: {', '.join(applied)}")

    # Initialen Super Admin erstellen falls keiner existiert
    from app.models.user import User
    from app.core.auth import hash_password

    factory = get_async_session_factory()
    async with factory() as session:
        result = await session.execute(
            text("SELECT COUNT(*) FROM users WHERE global_role = 'super_admin'")
        )
        count = result.scalar()
        if count == 0:
            # Kein hartcodiertes admin/admin mehr: Random-Passwort erzeugen
            # und einmalig in den Startlog ausgeben. Muss beim ersten Login
            # geändert werden. Wird danach nicht wieder angezeigt — bei
            # Verlust muss ein neuer Super-Admin per DB-Reset angelegt
            # werden.
            import secrets

            initial_password = secrets.token_urlsafe(16)
            admin = User(
                username="admin",
                email="admin@nexuspanel.local",
                password_hash=hash_password(initial_password),
                global_role="super_admin",
            )
            session.add(admin)
            await session.commit()

            _boot_logger = logging.getLogger(__name__)
            _boot_logger.warning("=" * 70)
            _boot_logger.warning("Initialer Super-Admin angelegt.")
            _boot_logger.warning("  Benutzername: admin")
            _boot_logger.warning("  Passwort:     %s", initial_password)
            _boot_logger.warning(
                "  Bitte SOFORT ändern und Passwort danach aus Logs löschen."
            )
            _boot_logger.warning("=" * 70)

    # Multi-Node: Standard-Region + lokalen Node sicherstellen, Bestand nachtragen.
    from app.services.nodes import ensure_local_node
    async with factory() as session:
        await ensure_local_node(session)
        await session.commit()
        # WireGuard-Peers melden (heilt einen neu gestarteten wg-Dienst); ohne
        # eingerichtetes WireGuard oder bei nicht erreichbarem Dienst: kein Fehler.
        from app.services import wireguard
        await wireguard.sync_peers(session, strict=False)
    # Umzüge, die ein Neustart unterbrochen hat, wieder freigeben.
    from app.services.migration import recover_interrupted
    await recover_interrupted()

    # Default-Rollen für jede Org seeden (idempotent).
    # Super-Admins bekommen KEINE Membership — Zugriff erfolgt rein über
    # global_role und den Bypass in resolve_permissions.
    from app.services.role_service import RoleService
    from app.models.organization import Organization, OrgMembership
    from sqlalchemy import select as _select, delete as _delete
    async with factory() as session:
        orgs = (await session.execute(_select(Organization))).scalars().all()
        service = RoleService(session)
        for org in orgs:
            await service.ensure_default_roles(org.id)

        # Bestehende Super-Admin-Memberships entfernen (Reset, Variante A)
        super_admin_ids = (await session.execute(
            _select(User.id).where(User.global_role == "super_admin")
        )).scalars().all()
        if super_admin_ids:
            await session.execute(
                _delete(OrgMembership).where(OrgMembership.user_id.in_(super_admin_ids))
            )
        await session.commit()

    # Template-Seed: System-Templates aus YAML in die DB importieren
    # (Phase 1 des Template-Builders, ADR 0002). Idempotent — bei Fehlern
    # wird geloggt, der Start aber nicht abgebrochen.
    try:
        from app.services.template_seed import seed_system_templates

        async with factory() as session:
            stats = await seed_system_templates(session)
            print(
                "[template_seed] System-Templates: "
                f"{stats['created']} neu, {stats['updated']} aktualisiert, "
                f"{stats['skipped']} übersprungen"
            )
    except Exception as exc:  # pragma: no cover — defensiver Lifespan-Hook
        logging.getLogger(__name__).exception(
            "[template_seed] Fehler beim Seeden der System-Templates: %s", exc
        )

    # Scheduler fuer automatische Server-Zeitplaene starten
    from app.api.schedules import start_scheduler
    start_scheduler()

    # Usage-Sampler starten (schreibt alle 5 min UsageRecords pro Org —
    # Datengrundlage für Billing-Preview und spätere Rechnungserzeugung)
    from app.services.usage_sampler import start_usage_sampler
    start_usage_sampler()

    # Invoice-Scheduler starten (prueft alle 6 h, ob fuer den Vor-Monat
    # bereits Rechnungen existieren — sonst Monatslauf nachholen).
    from app.services.invoice_scheduler import start_invoice_scheduler
    start_invoice_scheduler()

    # Usage-Retention starten (verdichtet taeglich Samples aelter als 90 Tage
    # zu Stundenwerten — nur bis zum Ende des letzten abgerechneten Zeitraums).
    from app.services.usage_retention import start_usage_retention
    start_usage_retention()

    # Login-Versuche aufraeumen (taeglich, Aufbewahrung per
    # LOGIN_ATTEMPT_RETENTION_DAYS — sonst waechst die Tabelle bei einem
    # laufenden Angriff unbegrenzt).
    from app.services.login_guard import start_login_attempt_cleanup
    start_login_attempt_cleanup()

    # Docker-Event-Listener starten: schreibt Statuswechsel in die DB und auf
    # den Event-Bus — auch bei Absturz oder `docker stop` außerhalb des Panels.
    # Multi-Node: `node_monitor` startet den Listener des lokalen Nodes sofort
    # und je erreichbarem entferntem Node einen weiteren; dazu der Heartbeat.
    from app.services import node_monitor
    from app.services.live_sampler import run_live_sampler

    live_stop = asyncio.Event()
    live_tasks = [
        asyncio.create_task(node_monitor.run(live_stop)),
        # Tastet Ressourcen aller laufenden Server ab (30-Minuten-Verlauf) und
        # Spielerlisten nur für Server, die gerade jemand offen hat.
        asyncio.create_task(run_live_sampler(live_stop)),
    ]

    try:
        yield
    finally:
        live_stop.set()
        for task in live_tasks:
            task.cancel()
        await asyncio.gather(*live_tasks, return_exceptions=True)
        get_sync_engine().dispose()


def create_app() -> FastAPI:
    """Factory-Funktion für die FastAPI-App."""
    # Logging initialisieren (muss VOR allem anderen kommen)
    # Production-Default: INFO, DEBUG nur wenn settings.debug=True
    log_level = logging.DEBUG if settings.debug else logging.INFO
    setup_logging(log_dir='/ai/logs/nexuspanel/backend', level=log_level)
    logger = logging.getLogger(__name__)
    logger.info('NexusPanel Backend startet...')

    # Encryption-Key beim Startup validieren — frühzeitiger Crash
    # ist besser als ein scheinbar laufender Service mit kaputter
    # RCON-/Secret-Verschlüsselung.
    from app.core.encryption import validate_encryption_key
    validate_encryption_key()

    app = FastAPI(
        title="NexusPanel",
        description="Self-hosted Game Server Management",
        version="0.1.0",
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        lifespan=lifespan,
    )

    # Logging Middleware (muss als ERSTES hinzugefügt werden)
    app.add_middleware(LoggingMiddleware)

    # Error Handler registrieren (mit Logging)
    from app.core.logging_config import log_error

    @app.exception_handler(Exception)
    async def global_exception_handler(request, exc):
        """Fängt alle nicht behandelten Exceptions und loggt sie"""
        from fastapi.responses import JSONResponse
        log_error(
            f'Unhandled exception: {exc}',
            error=exc,
            extra={
                'path': request.url.path if hasattr(request, 'url') else 'unknown',
                'method': request.method if hasattr(request, 'method') else 'unknown',
            },
            level=logging.CRITICAL,
        )
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Interner Serverfehler", "details": {}}},
        )

    register_error_handlers(app)

    # Body-Size-Limit (H6): früh ablehnen, bevor der Multipart-Parser läuft.
    app.add_middleware(BodySizeLimitMiddleware)
    # Rate Limiting Middleware
    app.add_middleware(RateLimitMiddleware)
    # CSP Middleware
    app.add_middleware(CSPMiddleware)
    # CORS Middleware — erlaubte Origins kommen aus settings.cors_origins.
    # A5: Wenn ein Wildcard "*" in der Origin-Liste steht, muss
    # allow_credentials zwingend False sein — der Browser lehnt Cookies bei
    # Wildcard-CORS ohnehin ab, und die Kombination aus beidem birgt das
    # Risiko, dass eine spätere Nachlässigkeit (z.B. `allow_origins=["*"]`
    # in einem anderen App-Setup) zum Credential-Leak führt.
    _cors_origins = settings.cors_origins
    _cors_allow_credentials = "*" not in _cors_origins
    if not _cors_allow_credentials:
        logger.warning(
            "CORS: Wildcard '*' in cors_origins gefunden — allow_credentials "
            "wird auf False erzwungen (A5). Auth-Cookies funktionieren nur "
            "gegen konkret erlaubte Origins."
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=_cors_allow_credentials,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Request-ID", "X-Correlation-ID"],
        max_age=600,
    )

    logger.info('Alle Middleware-Komponenten registriert')

    # API-Router registrieren
    from app.api.auth import router as auth_router
    from app.api.organizations import router as orgs_router
    from app.api.users import router as users_router
    from app.api.containers import router as containers_router
    from app.api.billing import router as billing_router
    from app.api.admin.billing import router as admin_billing_router
    from app.api.admin.billing import router_org as org_billing_router
    from app.api.admin.billing import router_admin_org as admin_org_invoices_router
    from app.api.admin.security import router as admin_security_router
    from app.api.admin.graph import router as admin_graph_router
    from app.api.admin.nodes import org_router as org_regions_router
    from app.api.admin.nodes import router as admin_nodes_router
    from app.api.websocket import router as ws_router
    from app.api.oidc import router as oidc_router
    from app.api.discord import (
        auth_router as discord_auth_router,
        callback_router as discord_callback_router,
        org_router as discord_org_router,
    )
    from app.api.players import router as players_router
    from app.api.activity import router as activity_router
    from app.api.profile import router as profile_router
    from app.api.search import router as search_router
    from app.api.stats import router as stats_router
    from app.api.admin_dashboard import router as admin_dashboard_router
    from app.api.system_health import router as system_health_router, router_logs
    from app.api.backups import router as backups_router, org_router as backups_org_router
    from app.api.schedules import router as schedules_router, org_router as schedules_org_router
    from app.api.invites import router as invites_router
    from app.api.files import router as files_router
    from app.api.palworld import router as palworld_router
    from app.api.factorio import router as factorio_router
    from app.api.space_engineers import router as space_engineers_router
    from app.api.minecraft import router as minecraft_router
    from app.api.notifications import router as notifications_router
    from app.api.templates import admin_router as admin_templates_router, global_router, org_templates_router
    from app.api.roles import router_global as roles_global_router, router_org as roles_org_router
    from app.api.tickets import router as tickets_router
    from app.api.runners import (
        runner_create_router,
        runner_router,
    )
    from app.api.api_keys import router as api_keys_router

    app.include_router(auth_router)
    app.include_router(orgs_router)
    app.include_router(users_router)
    app.include_router(containers_router)
    app.include_router(billing_router)
    app.include_router(admin_billing_router)
    app.include_router(admin_security_router)
    app.include_router(admin_graph_router)
    app.include_router(admin_nodes_router)
    app.include_router(org_regions_router)
    app.include_router(org_billing_router)
    app.include_router(admin_org_invoices_router)
    app.include_router(ws_router)
    app.include_router(oidc_router)
    app.include_router(discord_auth_router)
    app.include_router(discord_callback_router)
    app.include_router(discord_org_router)
    app.include_router(players_router)
    app.include_router(activity_router)
    app.include_router(profile_router)
    app.include_router(search_router)
    app.include_router(stats_router)
    app.include_router(admin_dashboard_router)
    app.include_router(system_health_router)
    app.include_router(router_logs)
    app.include_router(backups_router)
    app.include_router(backups_org_router)
    app.include_router(schedules_router)
    app.include_router(schedules_org_router)
    app.include_router(invites_router)
    app.include_router(files_router)
    app.include_router(palworld_router)
    app.include_router(factorio_router)
    app.include_router(space_engineers_router)
    app.include_router(minecraft_router)
    app.include_router(notifications_router)
    app.include_router(roles_global_router)
    app.include_router(roles_org_router)
    # Global Templates mit /api/templates prefix
    app.include_router(global_router)
    # Org Templates direkt ohne prefix für /orgs/{org_id}/templates
    app.include_router(org_templates_router, prefix="/api")
    # Admin-Templates: Cache-Reload fuer Super Admin
    app.include_router(admin_templates_router)
    # Tickets-Router
    app.include_router(tickets_router)
    # Python-Runner-Router (Template python_runner)
    app.include_router(runner_create_router)
    app.include_router(runner_router)
    # Eingeschränkte API-Schlüssel (docs/API_KEYS.md)
    app.include_router(api_keys_router)

    # Health-Check Endpoints
    @app.get("/health", response_model=HealthResponse, tags=["Health"])
    async def health() -> dict:
        """Liveness-Check."""
        return {"status": "ok"}

    @app.get("/ready", response_model=ReadyResponse, tags=["Health"])
    async def ready() -> dict:
        """Readiness-Check — prüft DB und Docker-Socket."""
        # DB prüfen
        db_status = "ok"
        try:
            async with get_async_session_factory()() as session:
                await session.execute(text("SELECT 1"))
        except Exception:
            db_status = "error"

        # Docker prüfen
        docker_status = "ok"
        def _docker_ping() -> None:
            client = get_docker_client()
            client.ping()
            client.close()

        try:
            # Ping im Thread: ein hängender Docker-Socket hielte sonst den Event-Loop an.
            await asyncio.to_thread(_docker_ping)
        except Exception:
            docker_status = "error"

        status = "ok" if db_status == "ok" and docker_status == "ok" else "degraded"
        return {"status": status, "db": db_status, "docker": docker_status}

    return app


app = create_app()
