"""Backup-Kontingent je Container durchsetzen (Rotation der ältesten Backups).

Das Kontingent wird pro Organisation gepflegt (`max_backup_gb_per_container`),
gilt aber **je Container**: gezählt wird die Summe aller abgeschlossenen Backups
eines einzelnen Servers. `0` bedeutet unbegrenzt.

Durchgesetzt wird **nach** einem erfolgreichen Backup — die endgültige Größe
eines tar-Archivs steht erst danach fest. Passt das frisch erzeugte Backup
allein nicht ins Kontingent, wird es wieder entfernt und als fehlgeschlagen
markiert; ältere Backups bleiben in diesem Fall unangetastet.
"""

import logging
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.backup import Backup
from app.models.organization import Organization
from app.models.server import Server

logger = logging.getLogger(__name__)

GB = 1024 ** 3


def _remove_file(path: str) -> None:
    """Backup-Datei entfernen; fehlende Datei ist kein Fehler."""
    try:
        os.remove(path)
    except FileNotFoundError:
        logger.warning("Backup-Datei bereits weg: %s", path)
    except OSError as exc:
        # Nicht abbrechen: der DB-Eintrag soll trotzdem verschwinden, sonst
        # bleibt die Buchhaltung dauerhaft über dem Kontingent hängen.
        logger.error("Backup-Datei %s nicht löschbar: %s", path, exc)


async def remaining_backup_bytes(session: AsyncSession, server: Server) -> int | None:
    """Noch freies Kontingent dieses Servers in Bytes; None = unbegrenzt.

    Wird **vor** dem Schreiben bestimmt und als Deckel an `_create_backup_sync`
    gereicht: Die Prüfung erst nach dem Schreiben ließ die Platte volllaufen —
    ein Backup beliebiger Größe (Sparse-Datei im Volume) lag erst einmal da.
    """
    from sqlalchemy import func

    org = (await session.execute(
        select(Organization).where(Organization.id == server.org_id)
    )).scalar_one_or_none()
    limit_gb = int(getattr(org, "max_backup_gb_per_container", 0) or 0) if org else 0
    if limit_gb <= 0:
        return None
    used = (await session.execute(
        select(func.coalesce(func.sum(Backup.size_bytes), 0)).where(
            Backup.server_id == server.id, Backup.status == "completed"
        )
    )).scalar_one()
    return max(limit_gb * GB - int(used or 0), 0)


async def enforce_backup_quota(session: AsyncSession, server_id: int) -> dict[str, Any]:
    """Kontingent für einen Server durchsetzen.

    Rückgabe (für Logging/Anzeige):
        limit_gb, used_bytes, deleted (Anzahl), freed_bytes, rejected (bool)
    """
    result: dict[str, Any] = {
        "limit_gb": 0, "used_bytes": 0, "deleted": 0,
        "freed_bytes": 0, "rejected": False,
    }

    server = (await session.execute(
        select(Server).where(Server.id == server_id)
    )).scalar_one_or_none()
    if server is None:
        return result

    org = (await session.execute(
        select(Organization).where(Organization.id == server.org_id)
    )).scalar_one_or_none()
    limit_gb = int(getattr(org, "max_backup_gb_per_container", 0) or 0) if org else 0
    result["limit_gb"] = limit_gb

    # Nur abgeschlossene Backups zählen — laufende/fehlgeschlagene haben keine
    # belastbare Größe und dürfen nicht wegrotiert werden.
    backups = list((await session.execute(
        select(Backup)
        .where(Backup.server_id == server_id, Backup.status == "completed")
        .order_by(Backup.created_at.desc(), Backup.id.desc())
    )).scalars().all())

    used = sum(int(b.size_bytes or 0) for b in backups)
    result["used_bytes"] = used

    if limit_gb <= 0 or not backups:
        return result  # unbegrenzt oder nichts zu tun

    limit_bytes = limit_gb * GB
    if used <= limit_bytes:
        return result

    # Das neueste Backup ist das gerade erzeugte.
    newest = backups[0]
    if int(newest.size_bytes or 0) > limit_bytes:
        # Sprengt allein schon das Kontingent — zurücknehmen statt die
        # gesamte Historie dafür zu opfern.
        _remove_file(newest.file_path)
        newest.status = "failed"
        newest.error_message = (
            f"Backup ({newest.size_bytes / GB:.1f} GB) überschreitet allein das "
            f"Kontingent von {limit_gb} GB pro Container."
        )
        await session.flush()
        result["rejected"] = True
        result["used_bytes"] = used - int(newest.size_bytes or 0)
        logger.warning(
            "Backup %s für Server %s abgelehnt: %s GB > Limit %s GB",
            newest.id, server_id, round(int(newest.size_bytes or 0) / GB, 1), limit_gb,
        )
        return result

    # Von alt nach neu wegrotieren, bis es wieder passt. Das jüngste Backup
    # bleibt in jedem Fall erhalten.
    for old in reversed(backups[1:]):
        if used <= limit_bytes:
            break
        size = int(old.size_bytes or 0)
        _remove_file(old.file_path)
        await session.delete(old)
        used -= size
        result["deleted"] += 1
        result["freed_bytes"] += size
        logger.info(
            "Backup-Rotation Server %s: %s entfernt (%.1f GB frei)",
            server_id, old.filename, size / GB,
        )

    await session.flush()
    result["used_bytes"] = used
    return result
