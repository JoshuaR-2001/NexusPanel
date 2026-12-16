"""Datei-Explorer fuer Server-Container ueber Docker get_archive/put_archive."""

import asyncio
import difflib
import io
import logging
import mimetypes
import posixpath
import shlex
import stat
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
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
from app.services.docker import get_docker_client
from app.services.templates import get_template

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/files",
    tags=["Files"],
)

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_EDIT_BYTES = 1 * 1024 * 1024      # 1 MB Editor-Limit
DIFF_MAX_BYTES = 8 * 1024             # 8 KB Diff-Limit fürs Activity-Log
DIFF_READ_LIMIT = MAX_EDIT_BYTES      # Nur Dateien <=1MB zum Diffen einlesen
# H5: Harte Obergrenze pro Datei-Download. Ohne Grenze zog `get_archive` auf
# einem Verzeichnis (oder einer riesigen Datei) das gesamte Volume in den RAM
# des einzigen Backend-Prozesses → OOM durch eine niedrig privilegierte Rolle.
DOWNLOAD_MAX_BYTES = 200 * 1024 * 1024  # 200 MB
_READ_HARD_CAP = DOWNLOAD_MAX_BYTES     # absolute Speicherobergrenze für _read_file_bytes
# Für das Verzeichnis-Listing wird nur streamend gelesen (kein Puffern der
# Inhalte), daher ein großzügiges Durchsatz-Limit als reines Sicherheitsnetz
# gegen einen entarteten/endlosen Stream.
_LIST_HARD_CAP = 8 * 1024 * 1024 * 1024  # 8 GB


class _CapExceeded(Exception):
    """Interner Marker: der get_archive-Stream hat die Speicherobergrenze überschritten."""


class _CappedReader:
    """Datei-artiger Wrapper um den get_archive-Chunk-Iterator mit Byte-Deckel.

    `tarfile` im Streaming-Modus (`r|`) liest sequenziell; sobald mehr als
    `cap` Bytes aus dem Docker-Stream gezogen würden, bricht der Reader ab.
    Damit bleibt der Speicherverbrauch beschränkt, egal ob ein einzelner
    Riesenfile oder ein ganzer Verzeichnisbaum angefragt wurde.
    """

    def __init__(self, chunks, cap: int):
        self._it = iter(chunks)
        self._buf = b""
        self._total = 0
        self._cap = cap

    def read(self, n: int = -1) -> bytes:
        while n < 0 or len(self._buf) < n:
            try:
                chunk = next(self._it)
            except StopIteration:
                break
            self._total += len(chunk)
            if self._total > self._cap:
                raise _CapExceeded()
            self._buf += chunk
        if n < 0:
            n = len(self._buf)
        out, self._buf = self._buf[:n], self._buf[n:]
        return out


def _is_text_bytes(data: bytes) -> bool:
    """Heuristik: Datei als Text behandeln, wenn keine Null-Bytes und UTF-8-decodierbar."""
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _try_read_existing(container, abs_path: str) -> bytes | None:
    """Liest vorhandene Datei wenn klein genug, sonst None. Wirft nicht."""
    try:
        data, _ = _read_file_bytes(container, abs_path, max_bytes=DIFF_READ_LIMIT)
        return data
    except AppError:
        return None


def _build_text_diff(old: bytes | None, new: bytes, path: str) -> dict:
    """Erzeugt Diff-Metadaten + truncated Unified Diff für das Activity-Log.

    Rückgabe enthält immer size_after; size_before ist None wenn neue Datei.
    Wenn beide Seiten Text sind, kommt zusätzlich diff/lines_added/lines_removed dazu.
    """
    info: dict = {
        "path": path,
        "size_after": len(new),
        "size_before": len(old) if old is not None else None,
        "created": old is None,
    }
    new_is_text = _is_text_bytes(new)
    old_is_text = old is None or _is_text_bytes(old)
    info["is_text"] = bool(new_is_text and old_is_text)
    if not info["is_text"]:
        return info

    new_str = new.decode("utf-8", errors="replace")
    old_str = old.decode("utf-8", errors="replace") if old is not None else ""
    new_lines = new_str.splitlines()
    old_lines = old_str.splitlines()
    info["lines_after"] = len(new_lines)
    info["lines_before"] = len(old_lines) if old is not None else 0

    diff_lines = list(difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"a{path}", tofile=f"b{path}",
        lineterm="",
    ))
    info["lines_added"] = sum(
        1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++")
    )
    info["lines_removed"] = sum(
        1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---")
    )
    diff_text = "\n".join(diff_lines)
    diff_bytes = diff_text.encode("utf-8")
    if len(diff_bytes) > DIFF_MAX_BYTES:
        info["diff"] = diff_bytes[:DIFF_MAX_BYTES].decode("utf-8", errors="ignore")
        info["diff_truncated"] = True
    else:
        info["diff"] = diff_text
        info["diff_truncated"] = False
    return info


def _stat_path(container, abs_path: str) -> tuple[str | None, int | None]:
    """Liest Typ und Größe eines Pfades im Container. Gibt (type, size) oder (None, None)."""
    if container.status != "running":
        return None, None
    cmd = ["stat", "-c", "%F|%s", abs_path]
    res = container.exec_run(cmd, demux=False)
    if res.exit_code != 0:
        return None, None
    out = (res.output.decode("utf-8", errors="replace") if res.output else "").strip()
    if "|" not in out:
        return None, None
    ftype, _, size_s = out.partition("|")
    try:
        size = int(size_s)
    except ValueError:
        size = None
    if "directory" in ftype:
        return "dir", size
    if "regular" in ftype:
        return "file", size
    return ftype.strip() or None, size

# Zulässige Dateiendungen für Uploads
ALLOWED_EXTENSIONS = {
    # Bilder / Doku
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".txt", ".md",
    # Allgemeine Konfigurationen
    ".ini", ".cfg", ".conf", ".log",
    ".json", ".yaml", ".yml", ".toml", ".xml", ".properties", ".env",
    # Game-Server: Mods/Plugins/Datenpakete
    ".jar", ".zip", ".tar", ".tgz", ".gz", ".7z", ".rar",
    # Minecraft-spezifisch
    ".mcmeta", ".nbt", ".dat", ".dat_old", ".mca", ".mcr", ".schem", ".schematic", ".litematic",
    # Skripte / Datenbanken
    ".sh", ".bat", ".ps1", ".py", ".lua", ".js", ".sql", ".db", ".sqlite", ".sqlite3",
    # Sonstiges, das oft gebraucht wird
    ".csv", ".tsv", ".html", ".css",
}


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


async def _load_server(db: AsyncSession, org_id: int, server_id: int) -> Server:
    result = await db.execute(
        select(Server).where(Server.id == server_id, Server.org_id == org_id)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise AppError("SERVER_NOT_FOUND", "Server nicht gefunden", 404)
    return server


def _get_files_root(server: Server) -> str:
    """Wurzelverzeichnis im Container ermitteln.

    Reihenfolge: template.files.root → erstes Volume → /data
    """
    template = get_template(server.template_name)
    if template:
        files_cfg = template.get("files") or {}
        if isinstance(files_cfg, dict) and files_cfg.get("root"):
            return str(files_cfg["root"])
        volumes = template.get("volumes") or []
        if volumes and isinstance(volumes[0], dict) and volumes[0].get("container"):
            return str(volumes[0]["container"])
    return "/data"


def _resolve(root: str, path: str) -> str:
    """Pfad sicher gegen das Root-Verzeichnis auflösen (Jail).

    ACHTUNG: Dies ist eine reine String-Normalisierung. Symlinks im
    Container-Namespace (z.B. `/data/foo -> /etc/passwd`) werden hier NICHT
    erkannt — dafür ist `_check_symlink_safe` zuständig, das im Container
    ausgeführt werden muss (A8).
    """
    root_norm = posixpath.normpath("/" + root.lstrip("/"))
    if not path:
        path = "/"
    combined = posixpath.normpath(posixpath.join(root_norm, path.lstrip("/")))
    if combined != root_norm and not combined.startswith(root_norm + "/"):
        raise AppError("INVALID_PATH", "Pfad außerhalb des erlaubten Bereichs", 400)
    return combined


def _check_symlink_safe(container, abs_path: str, root: str) -> None:
    """A8: Verhindert, dass Symlinks aus dem Root-Verzeichnis herausführen.

    Nutzt `readlink -m` im Container, um alle Symlinks im Pfad aufzulösen
    (auch, wenn das letzte Segment noch nicht existiert — für Write-Ops).
    Der aufgelöste Real-Pfad muss weiterhin unterhalb von `root` liegen.

    Wird nur bei laufendem Container ausgeführt — bei gestopptem Container
    ist die einzige Operation, die nicht bereits `_exec_running` erfordert,
    das tar-basierte Fallback-Listing (`_list_dir`), das Symlinks ohnehin
    nur als Metadaten anzeigt und nicht dereferenziert.
    """
    if container.status != "running":
        return
    quoted = shlex.quote(abs_path)
    # readlink -m: canonicalize, folgt existierenden Symlinks, tolerant für
    # fehlende Endsegmente. exit 0 auch wenn nichts existiert.
    res = container.exec_run(
        ["sh", "-c", f"readlink -m -- {quoted}"], demux=False
    )
    if res.exit_code != 0:
        raise AppError("PATH_CHECK_FAILED", "Pfad konnte nicht geprüft werden", 500)
    _check_real_path(res.output.decode("utf-8", errors="replace") if res.output else "", root)


def _check_real_path(real: str, root: str) -> None:
    """Von `readlink -m` aufgelösten Pfad gegen `root` prüfen (A8)."""
    root_norm = posixpath.normpath("/" + root.lstrip("/"))
    real = real.strip()
    if not real:
        raise AppError("PATH_CHECK_FAILED", "Pfad konnte nicht geprüft werden", 500)
    real_norm = posixpath.normpath(real)
    if real_norm != root_norm and not real_norm.startswith(root_norm + "/"):
        raise AppError(
            "INVALID_PATH",
            "Pfad zeigt (via Symlink) außerhalb des erlaubten Bereichs",
            400,
        )


def _rel_to_root(root: str, abs_path: str) -> str:
    if abs_path == root:
        return "/"
    return "/" + posixpath.relpath(abs_path, root)


def _ensure_container(server: Server):
    if server.status == "migrating":
        raise AppError("SERVER_MIGRATING", "Der Server zieht gerade um — bitte warten", 409)
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)
    client = get_docker_client(docker_url(server.node_id))
    try:
        return client, client.containers.get(server.container_id)
    except NotFound:
        client.close()
        raise AppError("CONTAINER_NOT_FOUND", "Container nicht gefunden", 404)


_T = TypeVar("_T")


def _with_container_sync(server: Server, fn: Callable[..., _T]) -> _T:
    """Synchroner Helper: Docker-Client + Container holen, Funktion ausfuehren, sauber schliessen.

    Nicht direkt aus async-Endpoints aufrufen — IMMER ueber `_with_container`,
    damit der uvicorn-Event-Loop nicht blockiert. Die Docker-API ist
    durchgaengig synchron und kann Sekunden bis Minuten brauchen
    (z.B. `get_archive` ueber grosse Verzeichnisse). Wenn das im Event-Loop
    laeuft, frieren alle anderen API-Antworten ein.
    """
    client, container = _ensure_container(server)
    try:
        return fn(container)
    finally:
        client.close()


async def _with_container(server: Server, fn: Callable[..., _T]) -> _T:
    """Async-Wrapper um `_with_container_sync` via Thread-Pool."""
    return await asyncio.to_thread(_with_container_sync, server, fn)


def _list_dir_via_exec(container, path: str, root: str) -> list[dict]:
    """Verzeichnis-Listing via `ls` im Container — schneller Pfad.

    Verwendet `ls -lA --time-style=full-iso`. Liefert nur Metadaten und
    ist deshalb dramatisch schneller als der tar-basierte Fallback
    (`_list_dir`), der das gesamte Verzeichnis-Archiv in den Speicher zieht.
    Bei einem Game-Server-Volume mit hunderten MB ist der Unterschied
    >100x (Sekunden vs. Minuten).

    Die Symlink-Prüfung (A8, wie `_check_symlink_safe`) läuft im selben
    Befehl: erste Ausgabezeile ist `readlink -m`, liegt sie außerhalb von
    `root`, bricht die Shell vor `ls` ab (Exit 4). Python prüft danach noch
    einmal selbst — gleiche Fehler wie bisher, nur ein exec statt zwei.
    """
    quoted = shlex.quote(path)
    root_q = shlex.quote(posixpath.normpath("/" + root.lstrip("/")))
    cmd = [
        "sh",
        "-c",
        f"real=$(readlink -m -- {quoted}) || exit 5; printf '%s\\n' \"$real\"; "
        f"case \"$real\" in {root_q}|{root_q}/*) ;; *) exit 4;; esac; "
        f"cd {quoted} 2>/dev/null || exit 2; ls -lA --time-style=full-iso 2>/dev/null || exit 3",
    ]
    res = container.exec_run(cmd, demux=False)
    if res.exit_code == 5:
        raise AppError("PATH_CHECK_FAILED", "Pfad konnte nicht geprüft werden", 500)
    output = res.output.decode("utf-8", errors="replace") if res.output else ""
    real, _, output = output.partition("\n")
    _check_real_path(real, root)
    if res.exit_code == 4:  # nur bei Zeilenumbruch im Pfad sieht Python oben nicht alles
        raise AppError("INVALID_PATH", "Pfad zeigt (via Symlink) außerhalb des erlaubten Bereichs", 400)
    if res.exit_code == 2:
        raise AppError("PATH_NOT_FOUND", "Pfad nicht gefunden", 404)
    if res.exit_code != 0:
        raise AppError("LIST_FAILED", "Verzeichnis-Listing fehlgeschlagen", 500)

    entries: list[dict] = []
    for line in output.splitlines():
        if not line or line.startswith("total "):
            continue
        # Format full-iso: "drwxr-xr-x 2 root root 4096 2024-01-01 12:00:00.000000000 +0000 name"
        parts = line.split(None, 8)
        if len(parts) < 9:
            continue
        mode_str, _links, _owner, _group, size_str, date_str, time_str, _tz, name = parts
        is_link = mode_str.startswith("l")
        is_dir = mode_str.startswith("d")
        # Symlink: "name -> target" — nur den linken Teil als Namen behalten.
        if is_link and " -> " in name:
            name = name.split(" -> ", 1)[0]
        try:
            size = int(size_str)
        except ValueError:
            size = 0
        # Datum + Zeit parsen, Nanosekunden abschneiden.
        mtime_iso: str | None
        try:
            time_clean = time_str.split(".")[0]
            mtime_iso = datetime.fromisoformat(f"{date_str}T{time_clean}").isoformat()
        except ValueError:
            mtime_iso = None
        entries.append({
            "name": name,
            "type": "dir" if is_dir else ("link" if is_link else "file"),
            "size": size,
            "mtime": mtime_iso,
            "mode": mode_str,
        })

    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    return entries


def _list_dir(container, path: str) -> list[dict]:
    """Verzeichnis-Inhalt via get_archive lesen (Fallback fuer gestoppte Container).

    Wird nur fuer Container im Status != "running" verwendet, da `exec_run` dort
    scheitert. H5: Der Tar-Stream wird NICHT mehr komplett in den Speicher
    gepuffert (das war ein zweiter OOM-Vektor: `get_archive` auf ein großes
    Verzeichnis liefert auch die Datei-INHALTE). Stattdessen streamend durch
    tarfile, nur Metadaten je Eintrag; `_CappedReader` deckelt den Durchsatz als
    Sicherheitsnetz gegen einen entarteten Stream.
    """
    try:
        bits, _ = container.get_archive(path)
    except NotFound:
        raise AppError("PATH_NOT_FOUND", "Pfad nicht gefunden", 404)

    base = posixpath.basename(path.rstrip("/")) or posixpath.basename(path) or ""
    entries: list[dict] = []
    reader = _CappedReader(bits, _LIST_HARD_CAP)
    try:
        with tarfile.open(fileobj=reader, mode="r|") as tar:
            for member in tar:
                rel = member.name
                # Archiv enthält Verzeichnis selbst als ersten Eintrag
                if rel == base or rel == "." or rel == "./":
                    continue
                if rel.startswith(base + "/"):
                    rel = rel[len(base) + 1:]
                elif rel.startswith("./"):
                    rel = rel[2:]
                rel = rel.strip("/")
                if not rel or "/" in rel:
                    continue  # nur direkte Kinder
                etype = "dir" if member.isdir() else ("link" if member.issym() else "file")
                mode_bits = (stat.S_IFDIR if member.isdir() else stat.S_IFREG) | (member.mode & 0o7777)
                entries.append({
                    "name": rel,
                    "type": etype,
                    "size": member.size,
                    "mtime": datetime.fromtimestamp(member.mtime).isoformat() if member.mtime else None,
                    "mode": stat.filemode(mode_bits),
                })
    except _CapExceeded:
        raise AppError(
            "DIR_TOO_LARGE",
            "Verzeichnis ist zu groß zum Auflisten (Container läuft nicht)",
            400,
        )
    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    return entries


def _read_file_bytes(container, path: str, max_bytes: int | None = None) -> tuple[bytes, str]:
    try:
        bits, _ = container.get_archive(path)
    except NotFound:
        raise AppError("FILE_NOT_FOUND", "Datei nicht gefunden", 404)
    # H5: NICHT den ganzen Stream in einen BytesIO puffern (das war der
    # OOM-Vektor). Stattdessen streamend durch tarfile lesen, mit hartem
    # Byte-Deckel über `_CappedReader`.
    ceiling = max_bytes if max_bytes is not None else _READ_HARD_CAP
    name = posixpath.basename(path)
    # 64 KB Kopfraum für tar-Header/Padding, damit eine Datei GENAU an der
    # Grenze nicht fälschlich am Stream-Deckel scheitert. Die exakte logische
    # Grenze erzwingt weiterhin die `member.size`-Prüfung unten.
    reader = _CappedReader(bits, ceiling + (1 << 16))
    try:
        with tarfile.open(fileobj=reader, mode="r|") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                if member.size > ceiling:
                    raise AppError(
                        "FILE_TOO_LARGE",
                        f"Datei ist zu groß (max {ceiling // 1024} KB)",
                        400,
                    )
                f = tar.extractfile(member)
                if f is None:
                    raise AppError("READ_ERROR", "Datei konnte nicht gelesen werden", 500)
                return f.read(), name
    except _CapExceeded:
        raise AppError(
            "FILE_TOO_LARGE",
            f"Datei ist zu groß (max {ceiling // (1024 * 1024)} MB)",
            400,
        )
    raise AppError("FILE_NOT_FOUND", "Datei nicht gefunden", 404)


def _put_file(container, path: str, data: bytes, mode: int = 0o644) -> None:
    parent = posixpath.dirname(path) or "/"
    name = posixpath.basename(path)
    if not name:
        raise AppError("INVALID_PATH", "Kein Dateiname angegeben", 400)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        info.mode = mode
        info.mtime = int(datetime.now().timestamp())
        tar.addfile(info, io.BytesIO(data))
    if not container.put_archive(parent, tar_buf.getvalue()):
        raise AppError("WRITE_ERROR", "Schreiben fehlgeschlagen", 500)


def _put_dir(container, path: str) -> None:
    parent = posixpath.dirname(path) or "/"
    name = posixpath.basename(path)
    if not name:
        raise AppError("INVALID_PATH", "Kein Verzeichnisname angegeben", 400)
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        info.mtime = int(datetime.now().timestamp())
        tar.addfile(info)
    if not container.put_archive(parent, tar_buf.getvalue()):
        raise AppError("WRITE_ERROR", "Verzeichnis konnte nicht erstellt werden", 500)


def _exec_running(container, cmd: list[str]) -> tuple[int, str]:
    if container.status != "running":
        raise AppError("CONTAINER_STOPPED",
                       "Diese Aktion erfordert einen laufenden Server", 400)
    res = container.exec_run(cmd, demux=False)
    out = res.output.decode("utf-8", errors="replace") if res.output else ""
    return res.exit_code, out


# === Schemas ===

class WriteRequest(BaseModel):
    path: str
    content: str


class MkdirRequest(BaseModel):
    path: str


class RenameRequest(BaseModel):
    from_path: str
    to_path: str


# === Endpoints ===

@router.get("/list")
async def list_files(
    org_id: int,
    server_id: int,
    path: str = Query("/"),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Verzeichnisinhalt auflisten."""
    # M7: Dateizugriff erfordert `server.files` (nicht nur `server.view`).
    # Andernfalls konnten Viewer/Guest jede Datei im Volume lesen — inkl.
    # server.properties mit RCON-Passwort, .env-Dateien und Spielerdaten.
    await _check_perm_async(db, user, membership, "server.files")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, path)
    def _list(c):
        if c.status == "running":
            return _list_dir_via_exec(c, abs_path, root)  # prüft Symlinks im selben exec
        return _list_dir(c, abs_path)

    entries = await _with_container(server, _list)
    return {"root": root, "path": _rel_to_root(root, abs_path), "entries": entries}


@router.get("/read")
async def read_file(
    org_id: int,
    server_id: int,
    path: str = Query(...),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Textdatei zum Editieren laden (max 1 MB)."""
    await _check_perm_async(db, user, membership, "server.files")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, path)

    def _do(c):
        _check_symlink_safe(c, abs_path, root)
        return _read_file_bytes(c, abs_path, max_bytes=MAX_EDIT_BYTES)

    data, name = await _with_container(server, _do)
    try:
        return {"name": name, "content": data.decode("utf-8"), "size": len(data)}
    except UnicodeDecodeError:
        raise AppError("BINARY_FILE",
                       "Datei ist binär und kann nicht im Editor geöffnet werden", 400)


@router.get("/download")
async def download_file(
    org_id: int,
    server_id: int,
    path: str = Query(...),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Datei als Download streamen."""
    await _check_perm_async(db, user, membership, "server.files")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, path)

    def _do_download(c):
        _check_symlink_safe(c, abs_path, root)
        # H5: Bei laufendem Container zuerst statten — Verzeichnisse ablehnen,
        # damit `get_archive` nicht das ganze Volume (zig GB) in den Speicher
        # des einzigen Backend-Prozesses zieht.
        ftype, _size = _stat_path(c, abs_path)
        if ftype == "dir":
            raise AppError("IS_DIRECTORY", "Verzeichnisse können nicht heruntergeladen werden", 400)
        return _read_file_bytes(c, abs_path, max_bytes=DOWNLOAD_MAX_BYTES)

    data, name = await _with_container(server, _do_download)
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.put("/write")
async def write_file(
    org_id: int,
    server_id: int,
    body: WriteRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Textdatei speichern."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, body.path)
    data = body.content.encode("utf-8")
    if len(data) > MAX_EDIT_BYTES:
        raise AppError("FILE_TOO_LARGE", "Datei zu groß für Editor-Speichern", 400)

    def _do_write(c):
        _check_symlink_safe(c, abs_path, root)
        old = _try_read_existing(c, abs_path)
        _put_file(c, abs_path, data)
        return old

    old_data = await _with_container(server, _do_write)
    details = _build_text_diff(old_data, data, abs_path)
    await log_activity(
        db, user.id, "files.write", target_type="server", target_id=server.id,
        target_name=server.name, org_id=org_id, details=details,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True}


@router.post("/upload")
async def upload_file(
    org_id: int,
    server_id: int,
    request: Request,
    path: str = Query("/"),
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Datei hochladen (max 100 MB). Validiert Dateityp und Größe."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    filename = posixpath.basename(file.filename or "")
    if not filename or filename in (".", ".."):
        raise AppError("INVALID_FILENAME", "Ungültiger Dateiname", 400)

    # Prüfe Dateiendung
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AppError("INVALID_FILE_TYPE", f"Dateityp {ext} nicht erlaubt", 400)

    # MIME-Type wird nicht mehr geprüft — die Extension-Allowlist ist autoritativ.
    # (Game-Server-Dateien wie .jar/.zip haben MIME-Types, die der alte Check blockierte.)

    # Größe prüfen (vor dem kompletten Read!)
    if file.size and file.size > MAX_UPLOAD_BYTES:
        raise AppError("FILE_TOO_LARGE", "Datei überschreitet 100 MB Limit", 400)

    root = _get_files_root(server)
    abs_path = _resolve(root, posixpath.join(path, filename))
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise AppError("FILE_TOO_LARGE", "Datei überschreitet 100 MB Limit", 400)

    def _do_upload(c):
        _check_symlink_safe(c, abs_path, root)
        old = _try_read_existing(c, abs_path)
        _put_file(c, abs_path, data)
        return old

    old_data = await _with_container(server, _do_upload)
    details = _build_text_diff(old_data, data, abs_path)
    details["filename"] = filename
    details["overwritten"] = old_data is not None
    await log_activity(
        db, user.id, "files.upload", target_type="server", target_id=server.id,
        target_name=server.name, org_id=org_id,
        details=details,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True, "size": len(data), "name": filename}


@router.post("/mkdir")
async def make_dir(
    org_id: int,
    server_id: int,
    body: MkdirRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Neues Verzeichnis erstellen."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, body.path)

    def _do_mkdir(c):
        _check_symlink_safe(c, abs_path, root)
        _put_dir(c, abs_path)

    await _with_container(server, _do_mkdir)
    await log_activity(
        db, user.id, "files.mkdir", target_type="server", target_id=server.id,
        target_name=server.name, org_id=org_id, details={"path": abs_path},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True}


@router.delete("")
async def delete_path(
    org_id: int,
    server_id: int,
    request: Request,
    path: str = Query(...),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Datei oder Verzeichnis löschen (rekursiv). Erfordert laufenden Container."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_path = _resolve(root, path)
    if abs_path == root:
        raise AppError("INVALID_PATH",
                       "Wurzelverzeichnis kann nicht gelöscht werden", 400)

    def _do_delete(c):
        _check_symlink_safe(c, abs_path, root)
        ftype_, fsize_ = _stat_path(c, abs_path)
        old = None
        if ftype_ == "file":
            old = _try_read_existing(c, abs_path)
        code, out = _exec_running(c, ["rm", "-rf", "--", abs_path])
        if code != 0:
            raise AppError("DELETE_FAILED", f"Löschen fehlgeschlagen: {out}", 500)
        return ftype_, fsize_, old

    ftype, fsize, old_data = await _with_container(server, _do_delete)
    details: dict = {"path": abs_path, "type": ftype, "size_before": fsize}
    if old_data is not None and _is_text_bytes(old_data):
        details["lines_before"] = len(old_data.decode("utf-8", errors="replace").splitlines())
        details["is_text"] = True
    else:
        details["is_text"] = False
    await log_activity(
        db, user.id, "files.delete", target_type="server", target_id=server.id,
        target_name=server.name, org_id=org_id, details=details,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True}


@router.post("/rename")
async def rename_path(
    org_id: int,
    server_id: int,
    body: RenameRequest,
    request: Request,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Datei oder Verzeichnis umbenennen. Erfordert laufenden Container."""
    await _check_perm_async(db, user, membership, "server.edit")
    server = await _load_server(db, org_id, server_id)
    root = _get_files_root(server)
    abs_from = _resolve(root, body.from_path)
    abs_to = _resolve(root, body.to_path)
    if abs_from == root:
        raise AppError("INVALID_PATH",
                       "Wurzelverzeichnis kann nicht umbenannt werden", 400)

    def _do_rename(c):
        _check_symlink_safe(c, abs_from, root)
        _check_symlink_safe(c, abs_to, root)
        code_, out_ = _exec_running(c, ["mv", "--", abs_from, abs_to])
        if code_ != 0:
            raise AppError("RENAME_FAILED", f"Umbenennen fehlgeschlagen: {out_}", 500)

    await _with_container(server, _do_rename)
    await log_activity(
        db, user.id, "files.rename", target_type="server", target_id=server.id,
        target_name=server.name, org_id=org_id,
        details={"from": abs_from, "to": abs_to},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"ok": True}
