"""Server-Scheduling: Cron-artige Zeitplaene fuer Auto Start/Stop/Restart/Backup."""

import asyncio
import logging
from datetime import datetime, timezone

from croniter import croniter
from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import NotFoundError, PermissionDeniedError
from app.api.activity import log_activity
from app.models.base import get_db, get_async_session_factory
from app.models.organization import OrgMembership
from app.models.schedule import Schedule
from app.models.server import Server
from app.models.user import User
from app.services.docker import docker_url, start_container, stop_container, restart_container
from app.services.server_notifications import notify_org_members

logger = logging.getLogger(__name__)

# Zeitplan-Aktionen, die eine Benachrichtigung auslösen. `backup` fehlt
# absichtlich: Backup-Meldungen kommen erst mit dem übrigen Backup-Kanal, sonst
# meldete sich das geplante Backup, das manuelle aber nicht.
_NOTIFIED_ACTIONS = frozenset({"start", "stop", "restart"})

_SCHEDULE_TITLES = {
    "start": "Server nach Zeitplan gestartet",
    "stop": "Server nach Zeitplan gestoppt",
    "restart": "Server nach Zeitplan neu gestartet",
}

router = APIRouter(prefix="/api/admin", tags=["Schedules"])

# Org-gebundene Endpoints: Zeitplaene pro Server im Gamepanel
org_router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/schedules",
    tags=["Schedules"],
)

# Hintergrund-Task Referenz
_scheduler_task: asyncio.Task | None = None


def _require_super_admin(user: User) -> None:
    if user.global_role != "super_admin":
        raise PermissionDeniedError("Nur Super Admins haben Zugriff")


class ScheduleCreate(BaseModel):
    server_id: int
    name: str
    action: str  # start, stop, restart, backup
    cron_expression: str
    is_active: bool = True

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str) -> str:
        allowed = {"start", "stop", "restart", "backup"}
        if v not in allowed:
            raise ValueError(f"Aktion muss eine von {allowed} sein")
        return v

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: str) -> str:
        if not croniter.is_valid(v):
            raise ValueError(f"Ungueltiger Cron-Ausdruck: {v}")
        return v


class ScheduleUpdate(BaseModel):
    name: str | None = None
    action: str | None = None
    cron_expression: str | None = None
    is_active: bool | None = None

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str | None) -> str | None:
        if v is not None:
            allowed = {"start", "stop", "restart", "backup"}
            if v not in allowed:
                raise ValueError(f"Aktion muss eine von {allowed} sein")
        return v

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: str | None) -> str | None:
        if v is not None and not croniter.is_valid(v):
            raise ValueError(f"Ungueltiger Cron-Ausdruck: {v}")
        return v


@router.get("/schedules")
async def list_schedules(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Alle Zeitplaene auflisten."""
    _require_super_admin(user)

    result = await db.execute(
        select(Schedule, Server.name.label("server_name"))
        .outerjoin(Server, Schedule.server_id == Server.id)
        .order_by(Schedule.created_at.desc())
    )
    rows = result.all()

    schedules = []
    for row in rows:
        s = row.Schedule
        # Naechste Ausfuehrung berechnen
        cron = croniter(s.cron_expression, datetime.now(timezone.utc))
        next_run = cron.get_next(datetime)
        schedules.append({
            "id": s.id,
            "server_id": s.server_id,
            "server_name": row.server_name,
            "org_id": s.org_id,
            "name": s.name,
            "action": s.action,
            "cron_expression": s.cron_expression,
            "is_active": s.is_active,
            "last_run": s.last_run.isoformat() if s.last_run else None,
            "last_status": s.last_status,
            "next_run": next_run.isoformat(),
            "created_at": s.created_at.isoformat() if s.created_at else None,
        })
    return schedules


@router.post("/schedules")
async def create_schedule(
    data: ScheduleCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Neuen Zeitplan erstellen."""
    _require_super_admin(user)

    result = await db.execute(select(Server).where(Server.id == data.server_id))
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", data.server_id)

    schedule = Schedule(
        server_id=server.id,
        org_id=server.org_id,
        created_by=user.id,
        name=data.name,
        action=data.action,
        cron_expression=data.cron_expression,
        is_active=data.is_active,
    )
    db.add(schedule)
    await db.flush()

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.create",
        target_type="schedule",
        target_id=schedule.id,
        target_name=schedule.name,
        org_id=server.org_id,
        details={"server_id": server.id, "server_name": server.name, "action": schedule.action, "cron": schedule.cron_expression},
    )

    return {"id": schedule.id, "name": schedule.name, "status": "created"}


@router.put("/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: int,
    data: ScheduleUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan aktualisieren."""
    _require_super_admin(user)

    schedule = await db.get(Schedule, schedule_id)
    if schedule is None:
        raise NotFoundError("Zeitplan", schedule_id)

    if data.name is not None:
        schedule.name = data.name
    if data.action is not None:
        schedule.action = data.action
    # Fällig ist ein Plan, sobald der nächste Termin NACH last_run vergangen ist.
    # Nach einer Pause oder einem neuen Cron-Ausdruck läge dieser Termin in der
    # Vergangenheit und der Plan (z. B. „Stopp 03:00“) liefe binnen einer Minute.
    # Deshalb zählt ab jetzt.
    reaktiviert = data.is_active is True and not schedule.is_active
    cron_neu = data.cron_expression is not None and data.cron_expression != schedule.cron_expression
    if data.cron_expression is not None:
        schedule.cron_expression = data.cron_expression
    if data.is_active is not None:
        schedule.is_active = data.is_active
    if reaktiviert or cron_neu:
        schedule.last_run = datetime.now(timezone.utc)

    await db.flush()

    # Aktivität protokollieren
    details = {}
    for field in ["name", "action", "cron_expression", "is_active"]:
        if field in data.model_fields and hasattr(data, field):
            details[field] = getattr(schedule, field)
    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.update",
        target_type="schedule",
        target_id=schedule.id,
        target_name=schedule.name,
        org_id=schedule.org_id,
        details=details,
    )

    return {"id": schedule.id, "status": "updated"}


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(
    schedule_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan loeschen."""
    _require_super_admin(user)

    schedule = await db.get(Schedule, schedule_id)
    if schedule is None:
        raise NotFoundError("Zeitplan", schedule_id)

    await db.delete(schedule)

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.delete",
        target_type="schedule",
        target_id=schedule_id,
        target_name=schedule.name,
        org_id=schedule.org_id,
        details={"action": schedule.action, "cron": schedule.cron_expression},
    )

    return {"deleted": True}


@router.post("/schedules/{schedule_id}/test")
async def test_schedule(
    schedule_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan manuell ausfuehren (Test)."""
    _require_super_admin(user)

    schedule = await db.get(Schedule, schedule_id)
    if schedule is None:
        raise NotFoundError("Zeitplan", schedule_id)
    if not schedule.is_active:
        raise NotFoundError("Zeitplan", "inaktiv")

    await _execute_schedule(schedule_id)
    return {"message": "Zeitplan ausgefuehrt", "schedule_id": schedule_id}


async def _execute_schedule(schedule_id: int) -> None:
    """Einen einzelnen Zeitplan ausfuehren."""
    factory = get_async_session_factory()
    async with factory() as db:
        schedule = await db.get(Schedule, schedule_id)
        if not schedule or not schedule.is_active:
            return

        server = await db.get(Server, schedule.server_id)
        if not server or not server.container_id:
            schedule.last_run = datetime.now(timezone.utc)
            schedule.last_status = "failed"
            schedule.last_error = "Server oder Container nicht gefunden"
            await db.commit()
            return

        if server.status == "migrating":
            # Während eines Umzugs nichts starten/stoppen/sichern — der Lauf
            # wird übersprungen und beim nächsten Termin regulär ausgeführt.
            schedule.last_run = datetime.now(timezone.utc)
            schedule.last_status = "failed"
            schedule.last_error = "Übersprungen: Server zieht gerade um"
            await db.commit()
            return

        backup = None  # nur bei der Aktion „backup“ gesetzt; der except-Zweig räumt ihn auf
        try:
            action_map = {
                "start": start_container,
                "stop": stop_container,
                "restart": restart_container,
            }

            if schedule.action in action_map:
                extra = {}
                if schedule.action in ("stop", "restart"):
                    from app.services.docker import STOP_TIMEOUT_GRACEFUL
                    from app.services.graceful_stop import send_stop_command
                    if await send_stop_command(db, server):
                        extra["timeout"] = STOP_TIMEOUT_GRACEFUL
                success = await asyncio.to_thread(
                    action_map[schedule.action], server.container_id,
                    base_url=docker_url(server.node_id), **extra,
                )
                schedule.last_status = "success" if success else "failed"
                if not success:
                    schedule.last_error = f"{schedule.action} fehlgeschlagen"
            elif schedule.action == "backup":
                # Backup-Erstellung delegieren
                from app.api.backups import _create_backup_sync, _backup_filename, backup_paths
                from app.core.config import settings as app_settings
                from app.models.backup import Backup
                from app.services.backup_quota import enforce_backup_quota
                import os as _os

                # M2: gleicher traversal-sicherer Dateiname wie bei manuellen
                # Backups (server.id-Präfix + bereinigter Name), statt den rohen
                # Servernamen in den Pfad zu übernehmen.
                timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
                filename = _backup_filename(server, f"scheduled_{timestamp}")

                # Geplante Backups bekommen einen DB-Eintrag wie manuelle auch.
                # Vorher entstand nur die Datei — dadurch tauchten sie weder in
                # der Backup-Liste auf noch in der Kontingent-Buchhaltung.
                backup = Backup(
                    server_id=server.id,
                    org_id=server.org_id,
                    created_by=None,
                    filename=filename,
                    file_path=_os.path.join(app_settings.backup_path, filename),
                    status="running",
                )
                db.add(backup)
                await db.flush()

                paths = await backup_paths(db, server)
                from app.services.backup_quota import remaining_backup_bytes
                max_bytes = await remaining_backup_bytes(db, server)
                result = await asyncio.to_thread(
                    _create_backup_sync, server.container_id, app_settings.backup_path, filename,
                    docker_url(server.node_id), paths, max_bytes=max_bytes,
                )
                if result["success"]:
                    backup.status = "completed"
                    backup.size_bytes = result["size_bytes"]
                else:
                    backup.status = "failed"
                    backup.error_message = result.get("error", "Unbekannter Fehler")
                backup.completed_at = datetime.now(timezone.utc)
                await db.flush()

                if backup.status == "completed":
                    try:
                        quota = await enforce_backup_quota(db, server.id)
                        if quota["rejected"]:
                            # Backup war allein größer als das Kontingent —
                            # enforce_backup_quota hat es zurückgenommen.
                            result = {"success": False, "error": backup.error_message}
                        elif quota["deleted"]:
                            logger.info(
                                "Backup-Kontingent Server %s: %s ältere Backups rotiert "
                                "(Limit %s GB)",
                                server.id, quota["deleted"], quota["limit_gb"],
                            )
                    except Exception:
                        logger.exception(
                            "Backup-Kontingent konnte nicht durchgesetzt werden "
                            "(server_id=%s)", server.id,
                        )

                schedule.last_status = "success" if result["success"] else "failed"
                if not result["success"]:
                    schedule.last_error = result.get("error")
            else:
                schedule.last_status = "failed"
                schedule.last_error = f"Unbekannte Aktion: {schedule.action}"
        except Exception as e:
            schedule.last_status = "failed"
            schedule.last_error = str(e)
            logger.exception("Schedule %d Fehler", schedule_id)
            # _create_backup_sync wirft bei jedem Fehler — ohne das hier bliebe der
            # Backup-Eintrag für immer „running“ und die Teildatei auf der Platte.
            if backup is not None and backup.status == "running":
                backup.status = "failed"
                backup.error_message = str(e)
                backup.completed_at = datetime.now(timezone.utc)
                try:
                    import os as _os2
                    _os2.remove(backup.file_path)
                except OSError:
                    pass

        # Die Org über den geplanten Zustandswechsel informieren. Nur bei Erfolg
        # und nur für Zustandsaktionen — geplante Backups melden sich noch nicht
        # (dafür braucht es erst die Backup-Benachrichtigungen insgesamt).
        if schedule.action in _NOTIFIED_ACTIONS and schedule.last_status == "success":
            try:
                await notify_org_members(
                    db,
                    server,
                    type="server_schedule",
                    title=_SCHEDULE_TITLES[schedule.action],
                    message=f"„{server.name}“ — ausgelöst durch einen Zeitplan.",
                    extra_data={"action": schedule.action, "schedule_id": schedule.id},
                )
            except Exception:
                # Der Zeitplan selbst ist gelaufen; das darf an einer
                # fehlgeschlagenen Meldung nicht nachträglich scheitern.
                logger.exception(
                    "Benachrichtigung zu Zeitplan %d fehlgeschlagen", schedule_id
                )

        schedule.last_run = datetime.now(timezone.utc)
        await db.commit()
        if backup is not None:
            from app.services.event_topics import publish_backup_event
            publish_backup_event(server.id)


# ----------------------------------------------------------------------------
# Org-scoped Schedule-Endpoints (Gamepanel, Recht ``server.schedules``)
# ----------------------------------------------------------------------------


async def _load_org_server(db: AsyncSession, org_id: int, server_id: int) -> Server:
    """Server laden und pruefen, dass er zur Org gehoert."""
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    return server


async def _load_org_schedule(
    db: AsyncSession, org_id: int, server_id: int, schedule_id: int
) -> Schedule:
    """Schedule laden und pruefen, dass er zu Org und Server gehoert."""
    result = await db.execute(
        select(Schedule).where(
            Schedule.id == schedule_id,
            Schedule.org_id == org_id,
            Schedule.server_id == server_id,
        )
    )
    schedule = result.scalar_one_or_none()
    if schedule is None:
        raise NotFoundError("Zeitplan", schedule_id)
    return schedule


def _serialize_schedule(s: Schedule) -> dict:
    cron = croniter(s.cron_expression, datetime.now(timezone.utc))
    return {
        "id": s.id,
        "server_id": s.server_id,
        "org_id": s.org_id,
        "name": s.name,
        "action": s.action,
        "cron_expression": s.cron_expression,
        "is_active": s.is_active,
        "last_run": s.last_run.isoformat() if s.last_run else None,
        "last_status": s.last_status,
        "last_error": s.last_error,
        "next_run": cron.get_next(datetime).isoformat(),
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


class OrgScheduleCreate(BaseModel):
    name: str
    action: str  # start, stop, restart, backup
    cron_expression: str
    is_active: bool = True

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str) -> str:
        allowed = {"start", "stop", "restart", "backup"}
        if v not in allowed:
            raise ValueError(f"Aktion muss eine von {allowed} sein")
        return v

    @field_validator("cron_expression")
    @classmethod
    def validate_cron(cls, v: str) -> str:
        if not croniter.is_valid(v):
            raise ValueError(f"Ungueltiger Cron-Ausdruck: {v}")
        return v


@org_router.get("")
async def list_org_schedules(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Zeitplaene eines Servers auflisten.

    Berechtigung: ``server.view`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_org_server(db, org_id, server_id)

    result = await db.execute(
        select(Schedule)
        .where(Schedule.server_id == server.id)
        .order_by(Schedule.created_at.desc())
    )
    return [_serialize_schedule(s) for s in result.scalars().all()]


@org_router.post("")
async def create_org_schedule(
    org_id: int,
    server_id: int,
    data: OrgScheduleCreate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan fuer einen Server erstellen.

    Berechtigung: ``server.schedules`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.schedules")
    server = await _load_org_server(db, org_id, server_id)

    schedule = Schedule(
        server_id=server.id,
        org_id=server.org_id,
        created_by=user.id,
        name=data.name,
        action=data.action,
        cron_expression=data.cron_expression,
        is_active=data.is_active,
    )
    db.add(schedule)
    await db.flush()

    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.create",
        target_type="schedule",
        target_id=schedule.id,
        target_name=schedule.name,
        org_id=server.org_id,
        details={
            "server_id": server.id,
            "server_name": server.name,
            "action": schedule.action,
            "cron": schedule.cron_expression,
        },
    )

    return _serialize_schedule(schedule)


@org_router.put("/{schedule_id}")
async def update_org_schedule(
    org_id: int,
    server_id: int,
    schedule_id: int,
    data: ScheduleUpdate,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan aktualisieren.

    Berechtigung: ``server.schedules`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.schedules")
    schedule = await _load_org_schedule(db, org_id, server_id, schedule_id)

    if data.name is not None:
        schedule.name = data.name
    if data.action is not None:
        schedule.action = data.action
    if data.cron_expression is not None:
        schedule.cron_expression = data.cron_expression
    if data.is_active is not None:
        schedule.is_active = data.is_active

    await db.flush()

    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.update",
        target_type="schedule",
        target_id=schedule.id,
        target_name=schedule.name,
        org_id=schedule.org_id,
        details={
            "action": schedule.action,
            "cron": schedule.cron_expression,
            "is_active": schedule.is_active,
        },
    )

    return _serialize_schedule(schedule)


@org_router.delete("/{schedule_id}")
async def delete_org_schedule(
    org_id: int,
    server_id: int,
    schedule_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeitplan loeschen.

    Berechtigung: ``server.schedules`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.schedules")
    schedule = await _load_org_schedule(db, org_id, server_id, schedule_id)

    await db.delete(schedule)

    await log_activity(
        db=db,
        user_id=user.id,
        action="schedule.delete",
        target_type="schedule",
        target_id=schedule_id,
        target_name=schedule.name,
        org_id=schedule.org_id,
        details={"action": schedule.action, "cron": schedule.cron_expression},
    )

    return {"deleted": True}


async def run_scheduler() -> None:
    """Hintergrund-Loop der alle 60 Sekunden prüft ob Schedules faellig sind."""
    logger.info("Scheduler gestartet")
    while True:
        try:
            factory = get_async_session_factory()
            async with factory() as db:
                result = await db.execute(
                    select(Schedule).where(Schedule.is_active == True)  # noqa: E712
                )
                schedules = result.scalars().all()

                now = datetime.now(timezone.utc)
                for schedule in schedules:
                    # Prüfe ob die nächste Ausführung fällig ist
                    # Dazu berechnen wir den letzten Zeitpunkt, der vergangen sein muss
                    # base_time muss offset-naive sein für croniter
                    base_time = schedule.last_run or schedule.created_at or now.replace(tzinfo=None)
                    # Nächste Ausführung ab base_time
                    cron = croniter(schedule.cron_expression, base_time)
                    next_run = cron.get_next(datetime)
                    # next_run hat keine Zeitzone, also timezone-naive
                    if next_run.replace(tzinfo=None) <= now.replace(tzinfo=None):
                        logger.info("Schedule %d (%s) wird ausgefuehrt (next_run=%s)", schedule.id, schedule.name, next_run)
                        await _execute_schedule(schedule.id)
        except Exception:
            logger.exception("Scheduler-Loop Fehler")

        await asyncio.sleep(60)


def start_scheduler() -> None:
    """Scheduler-Task starten (einmalig beim App-Start aufrufen)."""
    global _scheduler_task
    if _scheduler_task is None or _scheduler_task.done():
        _scheduler_task = asyncio.create_task(run_scheduler())
