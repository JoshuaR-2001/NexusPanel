"""System-Health: Docker, DB, Disk-Status fuer Super Admins."""

import asyncio
import json
import shutil
from pathlib import Path
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.errors import AppError, PermissionDeniedError
from app.models.base import get_db
from app.models.user import User
from app.services.docker import get_docker_client

router = APIRouter(prefix="/api/admin", tags=["System Health"])
router_logs = APIRouter(prefix="/api/logs", tags=["Debug Logs"])

# S9: Obergrenze für einen einzelnen Frontend-Log-Eintrag. 64 KB ist grosszügig
# für einen Stacktrace samt Kontext und begrenzt zugleich, wie schnell sich die
# Host-Platte über diesen Endpunkt füllen lässt.
_MAX_LOG_ENTRY_BYTES = 64 * 1024


def _require_super_admin(user: User) -> None:
    if user.global_role != "super_admin":
        raise PermissionDeniedError("Nur Super Admins haben Zugriff")


def _get_docker_info() -> dict:
    """Docker-Daemon-Info und Container-Uebersicht."""
    try:
        client = get_docker_client()
        info = client.info()
        # Eine Listenabfrage für Container und eine für Images statt je Container
        # ein inspect plus eine Image-Abfrage (docker-py `containers.list`/`c.image`).
        # Felder wie bisher: kurze ID, Name, erster Tag sonst kurze Image-ID, Zustand.
        tags = {
            img["Id"]: [t for t in (img.get("RepoTags") or []) if t != "<none>:<none>"]
            for img in client.api.images()
        }
        container_list = []
        for c in client.api.containers(all=True):
            image_id = c.get("ImageID", "")
            image_tags = tags.get(image_id)
            container_list.append({
                "id": c["Id"][:12],
                "name": (c.get("Names") or [""])[0].lstrip("/"),
                "image": image_tags[0] if image_tags else image_id[:19],
                "status": c.get("State", "unknown"),
                "state": c.get("State", "unknown"),
            })
        result = {
            "status": "ok",
            "version": info.get("ServerVersion", "?"),
            "containers_running": info.get("ContainersRunning", 0),
            "containers_stopped": info.get("ContainersStopped", 0),
            "containers_total": info.get("Containers", 0),
            "images": info.get("Images", 0),
            "memory_total_gb": round(info.get("MemTotal", 0) / 1024**3, 1),
            "cpus": info.get("NCPU", 0),
            "containers": container_list,
        }
        client.close()
        return result
    except Exception as e:
        return {"status": "error", "error": str(e), "containers": []}


def _get_disk_usage() -> list[dict]:
    """Disk-Auslastung fuer relevante Pfade."""
    paths = ["/", "/home", settings.backup_path]
    result = []
    seen = set()
    for p in paths:
        path = Path(p)
        if not path.exists():
            continue
        try:
            usage = shutil.disk_usage(p)
            # Duplikate vermeiden (gleiche Partition)
            key = (usage.total, usage.free)
            if key in seen and p != "/":
                continue
            seen.add(key)
            result.append({
                "path": p,
                "total_gb": round(usage.total / 1024**3, 1),
                "used_gb": round(usage.used / 1024**3, 1),
                "free_gb": round(usage.free / 1024**3, 1),
                "percent": round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0,
            })
        except OSError:
            continue
    return result


@router.get("/health")
async def system_health(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """System-Health: Docker, DB, Disk."""
    _require_super_admin(user)

    # DB pruefen
    async def _db_info() -> tuple[str, dict]:
        db_info: dict = {}
        try:
            result = await db.execute(text("SELECT VERSION()"))
            db_info["version"] = result.scalar()
            result = await db.execute(text(
                "SELECT table_name, table_rows, ROUND(data_length/1024/1024, 2) as size_mb "
                "FROM information_schema.tables WHERE table_schema = :schema"
            ), {"schema": settings.db_name})
            tables = [{"name": row[0], "rows": row[1] or 0, "size_mb": float(row[2] or 0)} for row in result.all()]
            db_info["tables"] = tables
            db_info["total_size_mb"] = round(sum(t["size_mb"] for t in tables), 2)
        except Exception as e:
            return "error", {**db_info, "error": str(e)}
        return "ok", db_info

    # DB, Docker und Platte gleichzeitig (Docker und Platte blockierend -> Thread)
    (db_status, db_info), docker_info, disk_info = await asyncio.gather(
        _db_info(),
        asyncio.to_thread(_get_docker_info),
        asyncio.to_thread(_get_disk_usage),
    )

    overall = "ok"
    if db_status != "ok" or docker_info.get("status") != "ok":
        overall = "degraded"
    # Warnung bei >90% Disk
    for d in disk_info:
        if d["percent"] > 90:
            overall = "warning"

    return {
        "status": overall,
        "database": {"status": db_status, **db_info},
        "docker": docker_info,
        "disk": disk_info,
    }


# Debug-Logs: höchstens so viele Einträge, so weit zurück (since_hours wird gekappt,
# damit ein großer Wert nicht alle Logdateien in den Speicher zieht).
_MAX_DEBUG_LOGS = 1000
_MAX_SINCE_HOURS = 24 * 30
_BACKEND_LOGS_DIR = Path('/ai/logs/nexuspanel/backend')
# Spielraum für Einträge, die im Thread-Gewühl nicht ganz zeitlich geordnet in der Datei landen.
_ORDNUNG_SPIELRAUM_S = 60


def _zeilen_rueckwaerts(f, block: int = 64 * 1024):
    """Liefert die Zeilen einer Binärdatei vom Ende her (als bytes)."""
    pos = f.seek(0, 2)
    rest = b''
    while pos > 0:
        n = min(block, pos)
        pos -= n
        f.seek(pos)
        teile = (f.read(n) + rest).split(b'\n')
        rest = teile[0]
        for zeile in reversed(teile[1:]):
            yield zeile
    yield rest


def _ts_sekunden(entry: dict) -> Optional[float]:
    try:
        return datetime.fromisoformat(entry.get('timestamp', '')).timestamp()
    except (TypeError, ValueError):
        return None


def _read_debug_logs(level: Optional[str], log_type: Optional[str], since_hours: int) -> list[dict]:
    """Liest die neuesten Backend-Log-Einträge (neueste zuerst, höchstens 1000).

    Die Dateien werden vom Ende her gelesen (neueste Datei zuerst). Sind 1000
    Einträge da, bestimmt der älteste davon die Schwelle: ältere Zeilen und
    Dateien, die zuletzt davor geschrieben wurden, können nicht mehr unter die
    neuesten 1000 kommen und werden nicht gelesen.
    """
    cutoff = datetime.now().timestamp() - (since_hours * 3600)
    dateien = []
    for log_file in _BACKEND_LOGS_DIR.glob('*.json'):
        mtime = log_file.stat().st_mtime
        if mtime >= cutoff:
            dateien.append((mtime, log_file))
    dateien.sort(key=lambda d: d[0], reverse=True)

    logs: list[dict] = []
    schwelle: Optional[float] = None
    for mtime, log_file in dateien:
        if schwelle is not None and mtime < schwelle:
            break
        try:
            with open(log_file, 'rb') as f:
                for line in _zeilen_rueckwaerts(f):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        log_entry = json.loads(line)
                    except ValueError:
                        continue
                    if schwelle is not None:
                        ts = _ts_sekunden(log_entry)
                        if ts is not None and ts < schwelle:
                            break
                    if level and log_entry.get('level', '').upper() != level.upper():
                        continue
                    if log_type and log_entry.get('type', '') != log_type:
                        continue
                    logs.append(log_entry)
                    if schwelle is None and len(logs) >= _MAX_DEBUG_LOGS:
                        logs.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
                        aeltester = _ts_sekunden(logs[_MAX_DEBUG_LOGS - 1])
                        if aeltester is not None:
                            schwelle = aeltester - _ORDNUNG_SPIELRAUM_S
        except (OSError, IOError):
            continue

    # Nach Timestamp sortieren (neueste zuerst)
    logs.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
    return logs[:_MAX_DEBUG_LOGS]


@router_logs.get("/debug")
async def get_debug_logs(
    level: Optional[str] = Query(None, description="Filter by log level"),
    log_type: Optional[str] = Query(None, description="Filter by log type"),
    since_hours: Optional[int] = Query(24, description="Hours to look back"),
    _user: User = Depends(get_current_user),
) -> dict:
    """
    Ruft die neuesten Backend-Logs ab (höchstens 1000, neueste zuerst).
    Nur für Super-Admins.
    """
    # Prüfe ob User Super-Admin ist
    if _user.global_role != "super_admin":
        raise PermissionDeniedError("Nur Super-Admins können Logs einsehen")

    try:
        # Dateien lesen und parsen blockiert -> Thread
        logs = await asyncio.to_thread(
            _read_debug_logs, level, log_type, min(since_hours, _MAX_SINCE_HOURS)
        )
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "logs": [],
        }

    return {
        "status": "ok",
        "count": len(logs),
        "logs": logs,
    }


@router_logs.post("/debug")
async def store_debug_log(
    log_entry: dict,
    _user: Optional[User] = Depends(get_current_user),
) -> dict:
    """Speichert einen Frontend-Log-Eintrag.

    Erfordert Auth — `Optional[User]` täuscht: `Depends(get_current_user)`
    wirft bei fehlendem Token, das `Optional` macht daraus keinen anonymen
    Zugang. (Der alte Docstring behauptete das Gegenteil.)

    S9 (2026-07-25): Der Eintrag wird per Append in eine Datei unter
    `/ai/logs/nexuspanel/frontend` geschrieben — und das ist ein **Host-Mount**.
    Vorher ohne jede Größenbegrenzung und ohne Rate-Limit-Eintrag: ein
    angemeldeter Nutzer konnte damit die Platte des Hosts volllaufen lassen und
    so sämtliche Dienste unter `/home` mitreissen. Jetzt gedeckelt (siehe
    `_MAX_LOG_ENTRY_BYTES`), plus Rate-Limit für `/api/logs/` in
    `middleware/rate_limit.py`.
    """
    from app.core.logging_config import log_error, set_correlation_id

    # Größe des serialisierten Eintrags begrenzen. Bewusst nach dem Parsen
    # geprüft: FastAPI hat den Body ohnehin schon im Speicher, und so trifft
    # das Limit genau das, was tatsächlich geschrieben wird.
    serialized = json.dumps(log_entry, ensure_ascii=False)
    if len(serialized.encode('utf-8')) > _MAX_LOG_ENTRY_BYTES:
        raise AppError(
            'LOG_ENTRY_TOO_LARGE',
            f'Log-Eintrag überschreitet {_MAX_LOG_ENTRY_BYTES // 1024} KB',
            413,
        )

    # Correlation-ID setzen falls vorhanden
    cid = log_entry.get('correlationId')
    if cid:
        set_correlation_id(cid)

    # Log-Eintrag strukturiert speichern
    log_dir = Path('/ai/logs/nexuspanel/frontend')
    log_dir.mkdir(parents=True, exist_ok=True)

    log_file = log_dir / f'{datetime.now().strftime("%Y-%m-%d")}.json'

    try:
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(serialized + '\n')
    except (OSError, IOError) as e:
        log_error(f'Konnte Log nicht speichern: {e}', level=15)  # WARNING

    return {"status": "ok"}
