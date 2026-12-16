"""Backup-Management: Server-Volumes sichern und wiederherstellen."""

import asyncio
import logging
import os
import re
import tarfile
from datetime import datetime, timezone
from pathlib import Path

import docker

from app.services.docker import docker_url, get_docker_client
from app.services import expected_stops
from app.services.event_topics import publish_backup_event

logger = logging.getLogger(__name__)
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import NotFoundError, PermissionDeniedError, AppError
from app.api.activity import log_activity
from app.models.base import get_db, get_async_session_factory
from app.models.backup import Backup
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.api_keys import api_key_access

router = APIRouter(prefix="/api/admin", tags=["Backups"])
org_router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/backups",
    tags=["Backups"],
)

# A6: Maximale Backup-Größe für Restore. Verhindert, dass ein manipulierter
# oder korrupter Backup-Blob einen Container mit riesigen Daten flutet
# (DoS gegen Container-FS oder OOM im Docker-Daemon). 10 GiB entspricht dem
# derzeit angenommenen Worst-Case für Game-Server-Volumes; höhere Werte
# gehören explizit begründet in die Config.
MAX_RESTORE_BYTES = 10 * 1024 * 1024 * 1024  # 10 GiB
RESTORE_TIMEOUT = 3600  # Sekunden für put_archive


def _check_restore_size(file_path: str) -> None:
    """Wirft AppError, wenn Backup-Datei über MAX_RESTORE_BYTES liegt (A6)."""
    try:
        size = os.path.getsize(file_path)
    except OSError as exc:
        raise AppError("BACKUP_STAT_FAILED", f"Backup-Datei nicht lesbar: {exc}", 500)
    if size > MAX_RESTORE_BYTES:
        raise AppError(
            "BACKUP_TOO_LARGE",
            f"Backup ist zu groß für Restore ({size} Bytes > "
            f"{MAX_RESTORE_BYTES} Bytes). Grenze in api/backups.py anpassen, "
            f"wenn bewusst erwünscht.",
            413,
        )


def _require_super_admin(user: User) -> None:
    if user.global_role != "super_admin":
        raise PermissionDeniedError("Nur Super Admins haben Zugriff")


def _backup_filename(server: Server, timestamp: str) -> str:
    """Traversal-sicheren Dateinamen für ein Backup bilden (M2).

    Der Servername ist frei wählbar und wurde bisher direkt in den Dateipfad
    übernommen — ein Name wie ``../../ai/logs/x`` oder ein absoluter Pfad konnte
    damit aus `backup_path` ausbrechen. Jetzt: nur ``[A-Za-z0-9_.-]`` aus dem
    Namen, gedeckelt und von führenden Punkten/Bindestrichen befreit, plus die
    global eindeutige `server.id` als Präfix (verhindert zugleich
    org-übergreifende Namenskollisionen).
    """
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", server.name or "")[:40].strip("._-") or "server"
    return f"s{server.id}_{safe_name}_{timestamp}.tar"


def _assert_within_backup_path(full_path: str) -> None:
    """Stellt sicher, dass ein Zielpfad wirklich unter `backup_path` liegt."""
    root = os.path.realpath(settings.backup_path)
    resolved = os.path.realpath(full_path)
    if resolved != root and not resolved.startswith(root + os.sep):
        raise AppError("INVALID_BACKUP_PATH", "Ungültiger Backup-Pfad", 400)


class _ChunkReader:
    """Datei-artiger Wrapper um den get_archive-Chunk-Iterator (für tarfile im Modus r|)."""

    def __init__(self, chunks):
        self._it = iter(chunks)
        self._chunk = b""
        self._pos = 0

    def read(self, n: int = -1) -> bytes:
        out = bytearray()
        while n < 0 or len(out) < n:
            if self._pos >= len(self._chunk):
                try:
                    self._chunk, self._pos = next(self._it), 0
                except StopIteration:
                    break
            rest = len(self._chunk) - self._pos
            take = rest if n < 0 else min(n - len(out), rest)
            out += self._chunk[self._pos:self._pos + take]
            self._pos += take
        return bytes(out)


async def _quota_or_reject(db: AsyncSession, server: Server) -> int | None:
    """Freies Kontingent vor dem Start; ist nichts mehr frei, gar nicht erst anfangen."""
    from app.services.backup_quota import remaining_backup_bytes

    remaining = await remaining_backup_bytes(db, server)
    if remaining is not None and remaining <= 0:
        raise AppError(
            "BACKUP_QUOTA_EXCEEDED",
            "Das Backup-Kontingent dieses Servers ist aufgebraucht. Ältere Backups löschen oder Kontingent erhöhen.",
            413,
        )
    return remaining


async def backup_paths(db: AsyncSession, server: Server) -> list[str] | None:
    """Was ein Backup dieses Servers enthält: `files.root` des Templates (die Spieldaten,
    wie im Dateien-Tab). Ohne Angabe: None = alle Daten-Volumes des Containers."""
    from app.services.templates import get_effective_template

    template = await get_effective_template(db, server.template_name, server.org_id)
    root = ((template or {}).get("files") or {}).get("root")
    return [root] if root else None


def _backup_targets(container, paths: list[str] | None) -> list[str]:
    """Zu sichernde Container-Pfade. Gewünschte Pfade zählen nur, wenn sie in einem
    Volume liegen (sonst wären sie ohnehin nicht dauerhaft); sonst alle Volumes."""
    mounts = sorted(
        m["Destination"].rstrip("/") for m in container.attrs.get("Mounts", [])
        if m.get("Type") == "volume" and m.get("Destination")
    )
    wanted = [p.rstrip("/") for p in (paths or []) if p and p.rstrip("/")]
    wanted = [p for p in wanted if any(p == m or p.startswith(m + "/") for m in mounts)]
    return wanted or mounts


class _QuotaExceeded(Exception):
    """Interner Marker: das Backup hat beim Schreiben das Kontingent überschritten."""


class _CappedFile:
    """Schreibt in eine Datei und bricht ab, sobald mehr als `cap` Bytes geschrieben wurden.

    Gezählt werden die geschriebenen Archiv-Bytes — eine Sparse-Datei im Volume
    zählt also mit ihrer vollen Länge, nicht mit ihrer Belegung.
    """

    def __init__(self, fh, cap: int | None):
        self._fh, self._cap, self.written = fh, cap, 0

    def write(self, data: bytes) -> int:
        self.written += len(data)
        if self._cap is not None and self.written > self._cap:
            raise _QuotaExceeded()
        return self._fh.write(data)

    def close(self) -> None:
        self._fh.close()

    def __getattr__(self, name):
        return getattr(self._fh, name)


def _create_backup_sync(
    container_id: str, backup_path: str, filename: str, base_url: str | None = None,
    paths: list[str] | None = None, max_bytes: int | None = None,
) -> dict:
    """Backup eines Containers erstellen (blockierend).

    Gesichert werden nur die Spieldaten (`paths` bzw. die Daten-Volumes), nicht
    das ganze Container-Dateisystem: Mit Image und Spielinstallation war ein
    Space-Engineers-Backup 15 GB groß und über der Restore-Grenze, ein
    Minecraft-Backup lief beim Wiederherstellen in den Docker-Timeout. Das
    Archiv bleibt an „/“ verankert (volle Pfade), Restore und ältere Backups
    funktionieren unverändert.

    `max_bytes` (freies Kontingent, siehe backup_quota.remaining_backup_bytes):
    beim Überschreiten wird abgebrochen und die Teildatei entfernt — statt die
    Platte erst vollzuschreiben und das Kontingent danach zu prüfen.
    """
    client = get_docker_client(base_url)
    full_path = os.path.join(backup_path, filename)
    pfad_geprueft = False
    try:
        container = client.containers.get(container_id)

        # Backup-Verzeichnis erstellen
        os.makedirs(backup_path, exist_ok=True)
        # M2: doppelter Boden — der Pfad muss unter backup_path bleiben.
        _assert_within_backup_path(full_path)
        pfad_geprueft = True

        targets = _backup_targets(container, paths)
        if not targets:
            # Container ganz ohne Volume: wie früher das ganze Dateisystem.
            bits, _ = container.get_archive("/")
            with open(full_path, "wb") as raw:
                f = _CappedFile(raw, max_bytes)
                for chunk in bits:
                    f.write(chunk)
        else:
            with open(full_path, "wb") as raw, tarfile.open(fileobj=_CappedFile(raw, max_bytes), mode="w|") as out:
                for target in targets:
                    # get_archive liefert Einträge ab dem letzten Pfadteil
                    # ("instances/…") — auf den vollen Pfad ab „/“ umschreiben.
                    parent = os.path.dirname(target).lstrip("/")
                    bits, _ = container.get_archive(target)
                    with tarfile.open(fileobj=_ChunkReader(bits), mode="r|") as src:
                        for member in src:
                            if parent:
                                member.name = f"{parent}/{member.name}"
                                # Für lange oder Nicht-ASCII-Namen schreibt Docker einen
                                # PAX-Eintrag "path" — der hätte beim Schreiben Vorrang vor
                                # dem neuen Namen, die Datei läge im Archiv am alten Pfad.
                                member.pax_headers.pop("path", None)
                                if member.islnk():
                                    member.linkname = f"{parent}/{member.linkname}"
                                    member.pax_headers.pop("linkpath", None)
                            out.addfile(member, src.extractfile(member) if member.isfile() else None)
                            # tarfile merkt sich jeden Eintrag — bei 100.000 Dateien
                            # wüchse der Speicher des Backends um dreistellige MB.
                            src.members = []
                            out.members = []

        size = os.path.getsize(full_path)
        return {"success": True, "size_bytes": size}
    except Exception as e:
        if pfad_geprueft:
            try:
                os.remove(full_path)  # keine halbe Datei liegen lassen
            except OSError:
                pass
        if isinstance(e, _QuotaExceeded):
            raise AppError(
                "BACKUP_QUOTA_EXCEEDED",
                f"Backup abgebrochen: das Kontingent dieses Servers ({(max_bytes or 0) // (1024 * 1024)} MB frei) "
                "reicht dafür nicht. Ältere Backups löschen oder Kontingent erhöhen.",
                413,
            )
        raise AppError("BACKUP_ERROR", f"Backup fehlgeschlagen: {e}", 500)
    finally:
        client.close()


def _restore_backup_sync(container_id: str, file_path: str, base_url: str | None = None) -> dict:
    """Backup in einen Container wiederherstellen (blockierend)."""
    client = get_docker_client(base_url)
    try:
        container = client.containers.get(container_id)

        # Container muss gestoppt sein. Vormerken, sonst meldet der Absturzmelder
        # den eigenen Stopp als „Server unerwartet beendet“.
        was_running = container.status == "running"
        if was_running:
            expected_stops.mark_expected(container_id)
            container.stop(timeout=30)

        # Docker antwortet erst, wenn alles entpackt ist — mit dem Standard-Timeout
        # von 60 s brach jedes größere Restore ab und ließ den Server gestoppt zurück.
        client.api.timeout = RESTORE_TIMEOUT
        try:
            with open(file_path, "rb") as f:
                container.put_archive("/", f)
        finally:
            # Ein vorher gestoppter Server bleibt gestoppt; ein laufender kommt
            # auch nach einem Fehler wieder hoch.
            if was_running:
                try:
                    container.start()
                except Exception:
                    # Darf den eigentlichen Ausgang des Restores nicht verdecken.
                    logger.exception("Server nach Restore nicht wieder gestartet (%s)", container_id[:12])
        return {"success": True}
    except Exception as e:
        raise AppError("RESTORE_ERROR", f"Restore fehlgeschlagen: {e}", 500)
    finally:
        client.close()


@router.get("/backups")
async def list_backups(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Alle Backups auflisten."""
    _require_super_admin(user)

    result = await db.execute(
        select(Backup, Server.name.label("server_name"))
        .outerjoin(Server, Backup.server_id == Server.id)
        .order_by(Backup.created_at.desc())
    )
    rows = result.all()
    return [
        {
            "id": b.Backup.id,
            "server_id": b.Backup.server_id,
            "server_name": b.server_name,
            "org_id": b.Backup.org_id,
            "filename": b.Backup.filename,
            "size_bytes": b.Backup.size_bytes,
            "status": b.Backup.status,
            "error_message": b.Backup.error_message,
            "created_at": b.Backup.created_at.isoformat() if b.Backup.created_at else None,
            "completed_at": b.Backup.completed_at.isoformat() if b.Backup.completed_at else None,
        }
        for b in rows
    ]


@router.post("/backups")
async def create_backup(
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup fuer einen Server erstellen."""
    _require_super_admin(user)

    server_id = data.get("server_id")
    if not server_id:
        raise PermissionDeniedError("server_id ist erforderlich")

    result = await db.execute(select(Server).where(Server.id == server_id))
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)

    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)
    if not server.container_id:
        raise PermissionDeniedError("Server hat keinen Container")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    filename = _backup_filename(server, timestamp)

    backup = Backup(
        server_id=server.id,
        org_id=server.org_id,
        created_by=user.id,
        filename=filename,
        file_path=os.path.join(settings.backup_path, filename),
        status="running",
    )
    db.add(backup)
    await db.flush()
    backup_id = backup.id

    # Backup im Hintergrund ausfuehren
    container_id = server.container_id
    base_url = docker_url(server.node_id)
    paths = await backup_paths(db, server)
    max_bytes = await _quota_or_reject(db, server)
    async def _run_backup() -> None:
        try:
            result = await asyncio.to_thread(
                _create_backup_sync, container_id, settings.backup_path, filename, base_url, paths,
                max_bytes=max_bytes,
            )
        except Exception as exc:
            logger.exception("Backup-Task fehlgeschlagen (id=%s)", backup_id)
            result = {"success": False, "error": str(exc)}
        try:
            factory = get_async_session_factory()
            async with factory() as session:
                b = await session.get(Backup, backup_id)
                if b:
                    if result.get("success"):
                        b.status = "completed"
                        b.size_bytes = result["size_bytes"]
                    else:
                        b.status = "failed"
                        b.error_message = result.get("error", "Unbekannter Fehler")
                    b.completed_at = datetime.now(timezone.utc)
                    await session.commit()
                    # Kontingent des Containers durchsetzen (rotiert älteste
                    # Backups weg bzw. nimmt ein zu großes Backup zurück).
                    if b.status == "completed":
                        try:
                            from app.services.backup_quota import enforce_backup_quota
                            quota = await enforce_backup_quota(session, b.server_id)
                            await session.commit()
                            if quota["deleted"] or quota["rejected"]:
                                logger.info(
                                    "Backup-Kontingent Server %s: %s entfernt, "
                                    "abgelehnt=%s, Limit=%s GB",
                                    b.server_id, quota["deleted"],
                                    quota["rejected"], quota["limit_gb"],
                                )
                        except Exception:
                            logger.exception(
                                "Backup-Kontingent konnte nicht durchgesetzt werden "
                                "(server_id=%s)", b.server_id,
                            )
                    publish_backup_event(b.server_id)
        except Exception:
            logger.exception("Backup-Status-Update fehlgeschlagen (id=%s)", backup_id)

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.create",
        target_type="backup",
        target_id=backup_id,
        target_name=filename,
        org_id=server.org_id,
        details={"server_id": server_id, "server_name": server.name},
    )
    # Erst committen: der Task liest den Eintrag über eine eigene Session, und
    # wer auf die Meldung hin nachlädt, soll das neue Backup schon sehen.
    await db.commit()
    asyncio.create_task(_run_backup())
    publish_backup_event(server.id)

    return {"id": backup_id, "status": "running", "filename": filename}


@router.post("/backups/{backup_id}/restore")
async def restore_backup(
    backup_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup wiederherstellen."""
    _require_super_admin(user)

    backup = await db.get(Backup, backup_id)
    if backup is None:
        raise NotFoundError("Backup", backup_id)

    if backup.status != "completed":
        raise PermissionDeniedError("Nur abgeschlossene Backups koennen wiederhergestellt werden")

    if not Path(backup.file_path).exists():
        raise NotFoundError("Backup-Datei", backup.file_path)

    # A6: Größenlimit vor put_archive
    _check_restore_size(backup.file_path)

    result = await db.execute(select(Server).where(Server.id == backup.server_id))
    server = result.scalar_one_or_none()
    if server is None or not server.container_id:
        raise NotFoundError("Server/Container", backup.server_id)
    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)

    restore_result = await asyncio.to_thread(
        _restore_backup_sync, server.container_id, backup.file_path, docker_url(server.node_id)
    )

    if not restore_result["success"]:
        raise AppError("RESTORE_FAILED", f"Restore fehlgeschlagen: {restore_result.get('error')}", 500)

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.restore",
        target_type="backup",
        target_id=backup_id,
        target_name=backup.filename,
        org_id=server.org_id,
        details={"server_id": server.id, "server_name": server.name},
    )

    return {"status": "restored", "backup_id": backup_id, "server_id": server.id}


@router.delete("/backups/{backup_id}")
async def delete_backup(
    backup_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup loeschen (Datei + DB-Eintrag)."""
    _require_super_admin(user)

    backup = await db.get(Backup, backup_id)
    if backup is None:
        raise NotFoundError("Backup", backup_id)

    # Datei loeschen falls vorhanden
    path = Path(backup.file_path)
    if path.exists():
        path.unlink()

    await db.delete(backup)

    # Aktivität protokollieren
    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.delete",
        target_type="backup",
        target_id=backup_id,
        target_name=backup.filename,
        org_id=backup.org_id,
        details={"server_id": backup.server_id},
    )
    await db.commit()
    publish_backup_event(backup.server_id)

    return {"deleted": True}


@router.get("/backups/settings")
async def get_backup_settings(
    user: User = Depends(get_current_user),
) -> dict:
    """Aktuelle Backup-Einstellungen abrufen."""
    _require_super_admin(user)
    path = Path(settings.backup_path)
    exists = path.exists()
    return {
        "backup_path": settings.backup_path,
        "path_exists": exists,
    }


# ----------------------------------------------------------------------------
# Org-scoped Backup-Endpoints (für Owner und Mitglieder mit server.backups)
# ----------------------------------------------------------------------------


async def _load_server_for_org(
    db: AsyncSession, org_id: int, server_id: int
) -> Server:
    """Server laden und prüfen, dass er zur Org gehört."""
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise NotFoundError("Server", server_id)
    return server


def _serialize_backup(b: Backup, server_name: str | None = None) -> dict:
    return {
        "id": b.id,
        "server_id": b.server_id,
        "server_name": server_name,
        "org_id": b.org_id,
        "filename": b.filename,
        "size_bytes": b.size_bytes,
        "status": b.status,
        "error_message": b.error_message,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "completed_at": b.completed_at.isoformat() if b.completed_at else None,
    }


@org_router.get("")
@api_key_access("backup")
async def list_server_backups(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Backups eines Servers in einer Org auflisten.

    Berechtigung: ``server.view`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server_for_org(db, org_id, server_id)

    result = await db.execute(
        select(Backup).where(Backup.server_id == server.id).order_by(Backup.created_at.desc())
    )
    backups = result.scalars().all()
    return [_serialize_backup(b, server.name) for b in backups]


@org_router.get("/quota")
@api_key_access("backup")
async def get_server_backup_quota(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Belegtes Backup-Volumen und Kontingent dieses Servers.

    Eigener Endpunkt statt einer Erweiterung von ``list_server_backups`` —
    das liefert eine Liste, ein Umbau auf ein Objekt wäre ein Breaking Change
    für alle bestehenden Aufrufer.
    """
    from app.api.containers import _check_perm_async
    from app.models.organization import Organization
    from app.services.backup_quota import GB

    await _check_perm_async(db, user, membership, "server.view")
    server = await _load_server_for_org(db, org_id, server_id)

    org = (await db.execute(
        select(Organization).where(Organization.id == server.org_id)
    )).scalar_one_or_none()
    limit_gb = int(getattr(org, "max_backup_gb_per_container", 0) or 0) if org else 0

    used = (await db.execute(
        select(func.coalesce(func.sum(Backup.size_bytes), 0)).where(
            Backup.server_id == server.id, Backup.status == "completed"
        )
    )).scalar_one()

    return {
        "used_bytes": int(used or 0),
        "limit_gb": limit_gb,
        "limit_bytes": limit_gb * GB if limit_gb > 0 else 0,
        "unlimited": limit_gb <= 0,
    }


@org_router.post("")
@api_key_access("backup")
async def create_server_backup(
    org_id: int,
    server_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup für einen Server in einer Org erstellen.

    Berechtigung: ``server.backups`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.backups")
    server = await _load_server_for_org(db, org_id, server_id)

    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    filename = _backup_filename(server, timestamp)

    backup = Backup(
        server_id=server.id,
        org_id=server.org_id,
        created_by=user.id,
        filename=filename,
        file_path=os.path.join(settings.backup_path, filename),
        status="running",
    )
    db.add(backup)
    await db.flush()
    backup_id = backup.id
    container_id = server.container_id
    base_url = docker_url(server.node_id)
    paths = await backup_paths(db, server)
    max_bytes = await _quota_or_reject(db, server)

    async def _run_backup() -> None:
        try:
            res = await asyncio.to_thread(
                _create_backup_sync, container_id, settings.backup_path, filename, base_url, paths,
                max_bytes=max_bytes,
            )
        except Exception as exc:
            logger.exception("Backup-Task fehlgeschlagen (id=%s)", backup_id)
            res = {"success": False, "error": str(exc)}
        try:
            factory = get_async_session_factory()
            async with factory() as session:
                b = await session.get(Backup, backup_id)
                if b:
                    if res.get("success"):
                        b.status = "completed"
                        b.size_bytes = res["size_bytes"]
                    else:
                        b.status = "failed"
                        b.error_message = res.get("error", "Unbekannter Fehler")
                    b.completed_at = datetime.now(timezone.utc)
                    await session.commit()
                    # Kontingent des Containers durchsetzen (rotiert älteste
                    # Backups weg bzw. nimmt ein zu großes Backup zurück).
                    if b.status == "completed":
                        try:
                            from app.services.backup_quota import enforce_backup_quota
                            quota = await enforce_backup_quota(session, b.server_id)
                            await session.commit()
                            if quota["deleted"] or quota["rejected"]:
                                logger.info(
                                    "Backup-Kontingent Server %s: %s entfernt, "
                                    "abgelehnt=%s, Limit=%s GB",
                                    b.server_id, quota["deleted"],
                                    quota["rejected"], quota["limit_gb"],
                                )
                        except Exception:
                            logger.exception(
                                "Backup-Kontingent konnte nicht durchgesetzt werden "
                                "(server_id=%s)", b.server_id,
                            )
                    publish_backup_event(b.server_id)
        except Exception:
            logger.exception("Backup-Status-Update fehlgeschlagen (id=%s)", backup_id)

    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.create",
        target_type="backup",
        target_id=backup_id,
        target_name=filename,
        org_id=server.org_id,
        details={"server_id": server.id, "server_name": server.name},
    )
    # Erst committen: der Task liest den Eintrag über eine eigene Session, und
    # wer auf die Meldung hin nachlädt, soll das neue Backup schon sehen.
    await db.commit()
    asyncio.create_task(_run_backup())
    publish_backup_event(server.id)

    return {"id": backup_id, "status": "running", "filename": filename}


@org_router.post("/{backup_id}/restore")
async def restore_server_backup(
    org_id: int,
    server_id: int,
    backup_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup wiederherstellen.

    Berechtigung: ``server.backups`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.backups")
    server = await _load_server_for_org(db, org_id, server_id)

    backup = await db.get(Backup, backup_id)
    if backup is None or backup.server_id != server.id or backup.org_id != org_id:
        raise NotFoundError("Backup", backup_id)

    if backup.status != "completed":
        raise AppError(
            "BACKUP_NOT_READY",
            "Nur abgeschlossene Backups können wiederhergestellt werden",
            400,
        )

    if not Path(backup.file_path).exists():
        raise NotFoundError("Backup-Datei", backup.file_path)

    # A6: Größenlimit vor put_archive
    _check_restore_size(backup.file_path)

    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)

    restore_result = await asyncio.to_thread(
        _restore_backup_sync, server.container_id, backup.file_path, docker_url(server.node_id)
    )
    if not restore_result.get("success"):
        raise AppError(
            "RESTORE_FAILED",
            f"Restore fehlgeschlagen: {restore_result.get('error')}",
            500,
        )

    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.restore",
        target_type="backup",
        target_id=backup_id,
        target_name=backup.filename,
        org_id=server.org_id,
        details={"server_id": server.id, "server_name": server.name},
    )

    return {"status": "restored", "backup_id": backup_id, "server_id": server.id}


@org_router.delete("/{backup_id}")
async def delete_server_backup(
    org_id: int,
    server_id: int,
    backup_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Backup löschen (Datei + DB-Eintrag).

    Berechtigung: ``server.backups`` (oder Owner / Super-Admin).
    """
    from app.api.containers import _check_perm_async

    await _check_perm_async(db, user, membership, "server.backups")
    server = await _load_server_for_org(db, org_id, server_id)

    backup = await db.get(Backup, backup_id)
    if backup is None or backup.server_id != server.id or backup.org_id != org_id:
        raise NotFoundError("Backup", backup_id)

    path = Path(backup.file_path)
    if path.exists():
        try:
            path.unlink()
        except OSError as exc:
            raise AppError("DELETE_FAILED", f"Datei konnte nicht gelöscht werden: {exc}", 500)

    filename = backup.filename
    await db.delete(backup)

    await log_activity(
        db=db,
        user_id=user.id,
        action="backup.delete",
        target_type="backup",
        target_id=backup_id,
        target_name=filename,
        org_id=server.org_id,
        details={"server_id": server.id},
    )
    await db.commit()
    publish_backup_event(server.id)
    return {"deleted": True}
