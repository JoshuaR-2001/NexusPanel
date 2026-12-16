"""API-Endpunkte fuer Minecraft Java: Mod-/Plugin- und Modpack-Verwaltung.

Aufbau nach dem Muster von api/space_engineers.py. Zwei getrennte Wege, weil
die Eingriffe verschieden schwer wiegen:

* **Mods und Plugins** landen als Datei im Volume und wirken nach einem
  **Neustart**.
* **Modpacks** setzen Container-ENV und wirken erst nach einem **Recreate**;
  sie legen Modloader und Minecraft-Version fest.

Der Zielordner haengt am TYPE des Servers und wird ausschliesslich ueber
``services/mods.resolve_target()`` bestimmt — nie aus dem Request.
"""

import asyncio
import io
import json
import logging
import os
import posixpath
import tarfile
from datetime import datetime, timezone

from docker.errors import APIError, DockerException, NotFound
from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.api.backups import _ChunkReader
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services import mods as mods_service
from app.services.docker import docker_url
from app.services.docker import get_docker_client, read_container_file

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/orgs/{org_id}/servers/{server_id}/minecraft",
    tags=["Minecraft"],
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
    if server.template_name != "minecraft_java":
        raise AppError(
            "WRONG_TEMPLATE", "Nur fuer Minecraft-Java-Server verfuegbar", 400
        )
    return server


def _game_config(server: Server) -> dict:
    """Parst ``server.game_config`` (JSON-Text-Spalte) zu einem Dict.

    ``game_config`` ist in der DB ``Text``, nicht JSON — das ORM liefert also
    einen rohen String, keinen bereits geparsten Dict (siehe
    ``api/containers.py``, wo derselbe Fallback bereits so steht). Defektes
    oder fehlendes JSON liefert ein leeres Dict, statt die Anfrage crashen
    zu lassen.
    """
    if not server.game_config:
        return {}
    try:
        parsed = json.loads(server.game_config)
    except (ValueError, TypeError):
        logger.warning(
            "game_config fuer Server %s ist kein gueltiges JSON-Objekt", server.id
        )
        return {}
    return parsed if isinstance(parsed, dict) else {}


# Der ``TYPE``-Default aus ``templates/minecraft_java.yaml`` (config_fields).
# Als Konstante, weil drei Stellen darauf zurueckfallen — der Wert stand
# vorher dreimal als Literal im Modul.
DEFAULT_TYPE = "PAPER"


def _server_type(server: Server) -> str:
    """TYPE des Servers; Vorrang hat game_config, sonst der Template-Default."""
    cfg = _game_config(server)
    return str(cfg.get("TYPE") or DEFAULT_TYPE)


def _loader_hint(server: Server) -> str | None:
    """Modloader-Hinweis fuer Modpack-Server.

    Bei ``TYPE=MODRINTH``/``AUTO_CURSEFORGE`` steckt der Loader nicht im TYPE
    — den legt erst das Pack fest. Setzt jemand ``MODRINTH_LOADER`` in der
    ``game_config``, kann die Suche danach filtern; fehlt der Wert, ist das in
    Ordnung und die Suche filtert eben nicht nach Loader.
    """
    wert = _game_config(server).get("MODRINTH_LOADER")
    return str(wert) if wert else None


def _resolve_target(server: Server) -> mods_service.Target | None:
    """Einzige Stelle, an der Servertyp und Loader-Hinweis zusammenkommen.

    Damit koennen ``get_info`` und ``_target_or_400`` nicht auseinanderlaufen.
    """
    return mods_service.resolve_target(_server_type(server), _loader_hint(server))


def _target_or_400(server: Server) -> mods_service.Target:
    target = _resolve_target(server)
    if target is None:
        raise AppError(
            "NO_MOD_SUPPORT",
            f"Servertyp {_server_type(server)} unterstuetzt keine Mods oder Plugins",
            400,
        )
    return target


SIDECAR = ".nexus-mods.json"
# Dieselbe Zahl wie mods_service.MAX_DOWNLOAD, aber fuer den Upload-Pfad
# (Client -> Panel). Von dort abgeleitet statt neu vergeben, damit die
# 100-MB-Grenze nur an einer Stelle gepflegt wird.
MAX_UPLOAD = mods_service.MAX_DOWNLOAD


def _ensure_container(server: Server):
    """Docker-Client + Container fuer einen Server. Blockierend — nur ueber
    ``asyncio.to_thread`` aus einem Endpunkt aufrufen.

    Der Aufrufer schuldet ``client.close()`` (siehe ``get_docker_client``).
    Jeder Fehler nach dem Erstellen des Clients muss ihn deshalb selbst
    schliessen, bevor er weitergereicht wird — sonst leckt der Client bei
    jeder Nicht-``NotFound``-Exception aus ``containers.get()`` (z. B.
    ``APIError`` bei belastetem Daemon).
    """
    if not server.container_id:
        raise AppError("NO_CONTAINER", "Server hat keinen Container", 400)
    client = get_docker_client(docker_url(server.node_id))
    try:
        container = client.containers.get(server.container_id)
    except NotFound:
        client.close()
        raise AppError("CONTAINER_NOT_FOUND", "Container nicht gefunden", 404)
    except Exception as e:
        client.close()
        # Die rohe Docker-/Proxy-Fehlermeldung (Socket-, Netzwerk-, Interna)
        # gehoert ins Log, nicht in die HTTP-Antwort — sonst sieht jeder
        # Nutzer mit mod.view unter Umstaenden Details der Infrastruktur.
        logger.exception(
            "Docker-Fehler beim Zugriff auf Container von Server %s", server.id
        )
        raise AppError(
            "DOCKER_ERROR", "Der Container ist derzeit nicht erreichbar.", 500
        )
    return client, container


def _safe_name(name: str) -> str:
    """Erlaubt ausschliesslich einen schlichten .jar-Dateinamen.

    Kein Pfadanteil, keine andere Endung. Der Zielordner kommt immer aus
    resolve_target(); zusammen schliesst das jeden Ausbruch aus dem Ordner aus.
    """
    base = posixpath.basename(name or "")
    if base != name or not base or base.startswith("."):
        raise AppError("BAD_FILENAME", "Ungueltiger Dateiname", 422)
    if not base.lower().endswith(".jar"):
        raise AppError("BAD_EXTENSION", "Nur .jar-Dateien sind erlaubt", 422)
    return base


def _parse_sidecar(roh: bytes) -> dict:
    try:
        daten = json.loads(roh.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return daten if isinstance(daten, dict) else {}


# Laufender Container: Begleitdatei und Dateinamen in EINEM exec statt zwei
# Archivabrufen, die den ganzen Ordner (auf s3: 44 MB) uebertragen. Erst die
# Begleitdatei (JSON, enthaelt nie ein NUL), dann ein NUL, dann die Namen.
# ``find -type f`` ohne Tiefengrenze und ohne Symlinks entspricht genau dem,
# was der Archivweg bisher als ``isfile`` gezaehlt hat.
_LIST_CMD = (
    'cd "$1" 2>/dev/null || exit 2; '
    'if [ -f "$2" ] && [ ! -L "$2" ]; then cat "$2" 2>/dev/null; fi; '
    "printf '\\0'; find . -type f -print0 2>/dev/null"
)


def _list_folder_exec(container, folder: str) -> tuple[list[str], dict] | None:
    """Namen + Begleitdatei per exec; ``None``, wenn dieser Weg nicht geht."""
    try:
        res = container.exec_run(["sh", "-c", _LIST_CMD, "sh", folder, SIDECAR])
    except APIError:
        return None  # z. B. gerade gestoppt -> Archivweg
    if res.exit_code == 2:
        return [], {}
    if res.exit_code != 0:
        return None
    roh_sidecar, _, rest = (res.output or b"").partition(b"\0")
    namen = []
    for pfad in rest.split(b"\0"):
        name = posixpath.basename(pfad.decode("utf-8", errors="surrogateescape"))
        if name and name != SIDECAR:
            namen.append(name)
    return sorted(namen), (_parse_sidecar(roh_sidecar) if roh_sidecar else {})


def _list_folder_archive(container, folder: str) -> tuple[list[str], dict]:
    """Gestoppter Container: Archiv EINMAL durchlaufen, ohne es zu puffern.

    Die Begleitdatei wird im selben Durchlauf gelesen.
    """
    try:
        bits, _ = container.get_archive(folder)
    except NotFound:
        return [], {}
    sidecar_pfad = f"{posixpath.basename(folder.rstrip('/'))}/{SIDECAR}"
    namen: list[str] = []
    sidecar: dict = {}
    with tarfile.open(fileobj=_ChunkReader(bits), mode="r|") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = posixpath.basename(member.name)
            if member.name == sidecar_pfad:
                f = tar.extractfile(member)
                sidecar = _parse_sidecar(f.read()) if f is not None else {}
            elif name and name != SIDECAR:
                namen.append(name)
    return sorted(namen), sidecar


def _list_folder(container, folder: str) -> tuple[list[str], dict]:
    """Dateinamen im Zielordner (ohne Sidecar) und den Inhalt des Sidecars."""
    if container.status == "running":
        ergebnis = _list_folder_exec(container, folder)
        if ergebnis is not None:
            return ergebnis
    return _list_folder_archive(container, folder)


def _read_sidecar(container, folder: str) -> dict:
    raw = read_container_file(container, f"{folder}/{SIDECAR}")  # Größe gedeckelt (413)
    return _parse_sidecar(raw) if raw is not None else {}


def _put_binary(container, folder: str, filename: str, data: bytes) -> None:
    """Datei binaersicher in den Container schreiben — auch wenn er steht.

    Bewusst nicht wie SEs _write_file, das ``content.encode("utf-8")`` macht —
    eine .jar ist ein ZIP und ueberlebt das nicht.

    ``put_archive`` funktioniert unabhaengig vom Container-Status (siehe
    ``services/docker._put_archive_file``), ``exec_run`` dagegen nur bei
    einem laufenden Container ("Container not running" sonst). Das
    ``mkdir -p`` ist deshalb nur ein Best-Effort bei laufendem Container;
    das Zielverzeichnis existiert im Regelfall ohnehin, weil das Spiel-Image
    ``/data/mods``/``/data/plugins`` beim ersten Start selbst anlegt.
    """
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tar:
        info = tarfile.TarInfo(name=filename)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = int(datetime.now(timezone.utc).timestamp())
        tar.addfile(info, io.BytesIO(data))

    container.reload()
    if container.status == "running":
        container.exec_run(f"mkdir -p {folder}")

    try:
        ok = container.put_archive(folder, tar_buf.getvalue())
    except DockerException as e:
        raise AppError(
            "WRITE_ERROR", f"{filename} konnte nicht geschrieben werden: {e}", 500
        )
    if not ok:
        raise AppError("WRITE_ERROR", f"{filename} konnte nicht geschrieben werden", 500)


def _write_sidecar(container, folder: str, daten: dict) -> None:
    roh = json.dumps(daten, indent=2, ensure_ascii=False).encode("utf-8")
    _put_binary(container, folder, SIDECAR, roh)


def _remove_file(container, folder: str, name: str) -> None:
    """Entfernt eine Datei aus dem Zielordner.

    Anders als ``_put_binary`` (``put_archive``, status-unabhaengig) braucht
    das Entfernen ``exec_run`` und damit einen laufenden Container. Bei
    gestopptem Container eine verstaendliche ``AppError`` statt eines rohen
    Docker-Fehlers ("Container not running" waere ein nichtssagender 500).
    """
    container.reload()
    if container.status != "running":
        raise AppError(
            "CONTAINER_NOT_RUNNING",
            "Zum Entfernen eines Mods muss der Server laufen.",
            409,
        )
    code, _ = container.exec_run(["rm", "-f", f"{folder}/{name}"])
    if code != 0:
        raise AppError("DELETE_ERROR", f"{name} konnte nicht entfernt werden", 500)


def _inventory(container, folder: str) -> list[dict]:
    """Bestandsliste: Ordner ist Source-of-Truth, Sidecar liefert die Herkunft.

    Datei ohne Eintrag  -> "manuell hinzugefuegt"
    Eintrag ohne Datei  -> faellt raus (jemand hat sie im Datei-Manager geloescht)
    """
    dateien, sidecar = _list_folder(container, folder)
    ergebnis = []
    for name in dateien:
        meta = sidecar.get(name) or {}
        ergebnis.append({
            "filename": name,
            "source": meta.get("source", "manual"),
            "title": meta.get("title") or name,
            "project_id": meta.get("project_id"),
            "version_id": meta.get("version_id"),
            "installed_by": meta.get("installed_by"),
            "installed_at": meta.get("installed_at"),
        })
    return ergebnis


def _restart_hint() -> str:
    return "Gespeichert. Wirksam nach einem Neustart des Servers."


# --- Laufzeit-Ist-Werte -------------------------------------------------
#
# Bei einem Modpack-Server steht in ``game_config`` nur ``VERSION=LATEST``
# und ``TYPE=AUTO_CURSEFORGE``/``MODRINTH``: welche Minecraft-Version und
# welcher Modloader daraus werden, legt erst das Pack beim Start fest. Das
# Panel kann das nicht vorhersagen — es kann es nur **nachlesen**.
#
# Das itzg-Image hinterlaesst dafuer zwei Sorten Marker im Volume:
#
# 1. ``/data/.install-<quelle>.env`` — von mc-image-helper geschrieben,
#    sobald ein Pack installiert wurde. Enthaelt VERSION, TYPE (der echte
#    Loader) sowie Name und Fassung des Packs. Die genaueste Quelle.
# 2. ``/data/.<loader>-manifest.json`` — je Loader, mit ``minecraftVersion``
#    und ``timestamp``.
#
# Warum (1) Vorrang hat und (2) nach ``timestamp`` sortiert wird: alte
# Manifeste bleiben liegen. Auf Server 73 lag neben dem aktuellen
# ``.neoforge-manifest.json`` (1.21.1) noch ein ``.forge-manifest.json``
# eines frueheren Laufs mit 1.7.10 — wer einfach das erste gefundene nimmt,
# zeigt eine Version an, die seit Monaten nicht mehr laeuft.
INSTALL_ENVS = (
    "/data/.install-curseforge.env",
    "/data/.install-modrinth.env",
)
LOADER_MANIFESTS = {
    "/data/.neoforge-manifest.json": "NEOFORGE",
    "/data/.forge-manifest.json": "FORGE",
    "/data/.fabric-manifest.json": "FABRIC",
    "/data/.quilt-manifest.json": "QUILT",
    "/data/.papermc-manifest.json": "PAPER",
}
# Die Marker sind wenige hundert Byte. Die Grenze schuetzt davor, dass ein
# unerwartet grosser Treffer (oder ein Pfad, der auf ein Verzeichnis zeigt)
# den einen Uvicorn-Prozess volllaeuft — dieselbe Ueberlegung wie bei
# ``mods_service.MAX_DOWNLOAD``, nur zwei Groessenordnungen kleiner.
MAX_MARKER_BYTES = 256 * 1024


def _read_container_file(container, path: str) -> bytes | None:
    """Kleine Datei aus dem Container lesen. ``None``, wenn es sie nicht gibt.

    Ueber ``get_archive`` statt ``exec_run``, damit es auch bei **gestopptem**
    Container funktioniert (dasselbe Muster wie ``_read_sidecar``) — die
    Version eines gerade nicht laufenden Servers ist genau der Fall, in dem
    man sie im Panel sehen will.
    """
    try:
        bits, _ = container.get_archive(path)
    except NotFound:
        return None
    buf = io.BytesIO()
    for chunk in bits:
        buf.write(chunk)
        if buf.tell() > MAX_MARKER_BYTES:
            logger.warning("Marker %s ist unerwartet gross — ignoriert", path)
            return None
    buf.seek(0)
    with tarfile.open(fileobj=buf, mode="r|") as tar:
        for member in tar:
            if not member.isfile():
                continue
            f = tar.extractfile(member)
            return f.read() if f is not None else None
    return None


def _parse_env_marker(rohdaten: bytes) -> dict[str, str]:
    """``KEY="wert"``-Zeilen in ein Dict. Unbekannte Zeilen werden ignoriert."""
    werte: dict[str, str] = {}
    try:
        text = rohdaten.decode("utf-8")
    except UnicodeDecodeError:
        return werte
    for zeile in text.splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#") or "=" not in zeile:
            continue
        schluessel, _, wert = zeile.partition("=")
        werte[schluessel.strip()] = wert.strip().strip('"').strip("'")
    return werte


def _runtime_facts(container) -> dict:
    """Was beim letzten Start **tatsaechlich** installiert wurde.

    Blockierend — nur ueber ``asyncio.to_thread`` aufrufen. Liefert im
    Zweifel leere Felder statt einer Ausnahme: die Angabe ist erlaeuternd,
    sie darf die Oberflaeche nie scheitern lassen.
    """
    fakten = {"minecraft_version": None, "loader": None,
              "modpack_name": None, "modpack_version": None}

    for pfad in INSTALL_ENVS:
        rohdaten = _read_container_file(container, pfad)
        if rohdaten is None:
            continue
        env = _parse_env_marker(rohdaten)
        fakten["minecraft_version"] = env.get("VERSION") or None
        fakten["loader"] = (env.get("TYPE") or "").upper() or None
        fakten["modpack_name"] = env.get("MODPACK_NAME") or None
        fakten["modpack_version"] = env.get("MODPACK_VERSION") or None
        if fakten["minecraft_version"]:
            return fakten
        break

    # Kein Pack-Marker oder ohne Version darin: das juengste Loader-Manifest
    # gewinnt (siehe Kommentar oben zu liegengebliebenen Altmanifesten).
    bestes_datum = ""
    for pfad, loader in LOADER_MANIFESTS.items():
        rohdaten = _read_container_file(container, pfad)
        if rohdaten is None:
            continue
        try:
            daten = json.loads(rohdaten.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(daten, dict):
            continue
        version = daten.get("minecraftVersion")
        if not version:
            continue
        stempel = str(daten.get("timestamp") or "")
        if stempel >= bestes_datum:
            bestes_datum = stempel
            fakten["minecraft_version"] = str(version)
            fakten["loader"] = fakten["loader"] or loader
    return fakten


async def _runtime_facts_best_effort(server: Server) -> dict:
    """``_runtime_facts`` ohne Fehlerpfad nach aussen.

    Ein fehlender oder unerreichbarer Container ist hier kein Fehler,
    sondern schlicht „nichts nachzulesen"; der Aufrufer zeigt dann weiter
    den in der ``game_config`` gespeicherten Wert.
    """
    if not server.container_id:
        return {}
    client = None
    try:
        client, container = await asyncio.to_thread(_ensure_container, server)
        return await asyncio.to_thread(_runtime_facts, container)
    except AppError:
        return {}
    except Exception:
        logger.exception(
            "Laufzeit-Ist-Werte fuer Server %s nicht lesbar", server.id
        )
        return {}
    finally:
        if client is not None:
            client.close()


@router.get("/info")
async def get_info(
    org_id: int,
    server_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Servertyp und daraus abgeleiteter Ablageort — steuert die Oberflaeche.

    ``runtime`` enthaelt die **nachgelesenen** Ist-Werte aus dem Volume und
    ist nur bei gesetztem Modpack gefuellt. Nur dort lohnt der Docker-Zugriff:
    ohne Pack ist die ``game_config`` bereits die Wahrheit, mit Pack steht
    dort nur ``LATEST`` und der Pack-TYPE.
    """
    await _check_perm_async(db, user, membership, "mod.view")
    server = await _load_server(db, org_id, server_id)
    target = _resolve_target(server)
    cfg = _game_config(server)
    pack = _read_modpack(cfg)
    runtime = await _runtime_facts_best_effort(server) if pack["source"] else {}
    return {
        "type": _server_type(server),
        "game_version": cfg.get("VERSION"),
        "supported": target is not None,
        "kind": target.kind if target else None,
        "folder": target.folder if target else None,
        "modpack": pack,
        "runtime": runtime,
    }


@router.get("/mods/search")
async def search_mods(
    org_id: int,
    server_id: int,
    source: str,
    q: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.view")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)
    version = _game_config(server).get("VERSION")
    if version in ("LATEST", "", None):
        version = None
    hits = await mods_service.search(
        source=source, query=q, target=target, kind=target.kind,
        game_version=version, limit=20,
    )
    return {"source": source, "kind": target.kind, "results": hits}


@router.get("/modpacks/search")
async def search_modpacks(
    org_id: int,
    server_id: int,
    source: str,
    q: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.view")
    await _load_server(db, org_id, server_id)
    hits = await mods_service.search(
        source=source, query=q, target=None, kind="modpack",
        game_version=None, limit=20,
    )
    return {"source": source, "kind": "modpack", "results": hits}


@router.get("/mods/{source}/{project_id}/versions")
async def list_mod_versions(
    org_id: int,
    server_id: int,
    source: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Installierbare Versionen eines Projekts, zum Server passende zuerst.

    ``POST /mods`` verlangt eine ``version_id`` — ein Suchtreffer allein
    reicht also nicht. Unpassende Versionen werden mitgeliefert und nur
    markiert (``compatible``), nicht ausgesiebt: die Anbieterangaben sind
    unvollstaendig, ein Filter zeigte sonst eine leere Liste fuer eine Datei,
    die laeuft.
    """
    await _check_perm_async(db, user, membership, "mod.view")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)
    version = _game_config(server).get("VERSION")
    if version in ("LATEST", "", None):
        version = None
    versionen = await mods_service.list_versions(
        source=source, project_id=project_id, target=target, game_version=version,
    )
    return {"source": source, "game_version": version, "versions": versionen}


@router.get("/modpacks/{source}/{project_id}/versions")
async def list_modpack_versions(
    org_id: int,
    server_id: int,
    source: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Versionen eines Modpacks.

    Ohne ``target`` und ohne Spielversion: ein Pack bringt Loader und
    Minecraft-Version selbst mit, gegen die des Servers zu pruefen waere
    falsch herum.
    """
    await _check_perm_async(db, user, membership, "mod.view")
    await _load_server(db, org_id, server_id)
    versionen = await mods_service.list_versions(
        source=source, project_id=project_id, target=None, game_version=None,
    )
    return {"source": source, "game_version": None, "versions": versionen}


class InstallRequest(BaseModel):
    source: str
    project_id: str
    version_id: str


@router.get("/mods")
async def list_mods(
    org_id: int,
    server_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.view")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        mods = await asyncio.to_thread(_inventory, container, target.folder)
        return {"folder": target.folder, "kind": target.kind, "mods": mods}
    finally:
        client.close()


@router.post("/mods")
async def install_mod(
    org_id: int,
    server_id: int,
    payload: InstallRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.manage")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)

    # Container-Existenz zuerst pruefen: ein aussichtsloser Request soll nicht
    # erst einen unter Umstaenden grossen Download von Modrinth/CurseForge
    # ziehen, bevor er an einem fehlenden Container scheitert.
    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        filename, daten, titel = await mods_service.fetch_file(
            payload.source, payload.project_id, payload.version_id
        )
        filename = _safe_name(filename)
        if len(daten) > MAX_UPLOAD:
            raise AppError("FILE_TOO_LARGE", "Datei groesser als 100 MB", 422)

        await asyncio.to_thread(_put_binary, container, target.folder, filename, daten)
        sidecar = await asyncio.to_thread(_read_sidecar, container, target.folder)
        sidecar[filename] = {
            "source": payload.source,
            "project_id": payload.project_id,
            "version_id": payload.version_id,
            "title": titel,
            "installed_by": user.username,
            "installed_at": datetime.now(timezone.utc).isoformat(),
        }
        await asyncio.to_thread(_write_sidecar, container, target.folder, sidecar)
    finally:
        client.close()

    await log_activity(db, user_id=user.id, org_id=org_id, action="server.mod.install",
                       details={"server_id": server_id, "filename": filename,
                                "source": payload.source})
    return {"message": _restart_hint(), "filename": filename}


@router.post("/mods/upload")
async def upload_mod(
    org_id: int,
    server_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.manage")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)

    filename = _safe_name(file.filename or "")
    daten = await file.read()
    if len(daten) > MAX_UPLOAD:
        raise AppError("FILE_TOO_LARGE", "Datei groesser als 100 MB", 422)

    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        await asyncio.to_thread(_put_binary, container, target.folder, filename, daten)
        sidecar = await asyncio.to_thread(_read_sidecar, container, target.folder)
        sidecar[filename] = {
            "source": "upload",
            "title": filename,
            "installed_by": user.username,
            "installed_at": datetime.now(timezone.utc).isoformat(),
        }
        await asyncio.to_thread(_write_sidecar, container, target.folder, sidecar)
    finally:
        client.close()

    await log_activity(db, user_id=user.id, org_id=org_id, action="server.mod.upload",
                       details={"server_id": server_id, "filename": filename})
    return {"message": _restart_hint(), "filename": filename}


@router.delete("/mods/{filename}")
async def remove_mod(
    org_id: int,
    server_id: int,
    filename: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    await _check_perm_async(db, user, membership, "mod.manage")
    server = await _load_server(db, org_id, server_id)
    target = _target_or_400(server)
    name = _safe_name(filename)

    client, container = await asyncio.to_thread(_ensure_container, server)
    try:
        await asyncio.to_thread(_remove_file, container, target.folder, name)
        sidecar = await asyncio.to_thread(_read_sidecar, container, target.folder)
        sidecar.pop(name, None)
        await asyncio.to_thread(_write_sidecar, container, target.folder, sidecar)
    finally:
        client.close()

    await log_activity(db, user_id=user.id, org_id=org_id, action="server.mod.remove",
                       details={"server_id": server_id, "filename": name})
    return {"message": _restart_hint()}


# --- Modpacks -------------------------------------------------------------
#
# Modpacks werden nicht als Datei abgelegt, sondern ueber Container-ENV
# gesetzt: das Spiel-Image laedt das Pack beim Start selbst. ENV wird beim
# **Erzeugen** des Containers festgeschrieben, deshalb wirkt jede Aenderung
# hier erst nach einem Recreate — nicht nach einem blossen Neustart.

# Schluessel, die genau einen der beiden Wege beschreiben. Beim Wechsel der
# Quelle muessen die des jeweils anderen Weges verschwinden, sonst streiten
# sich zwei Pack-Quellen in derselben ENV. Die Pack-Schluessel selbst stehen
# **einmal** in ``services/mods.MODPACK_CONFIG_KEYS``, weil
# ``api/containers.update_server()`` dieselbe Liste zum Bewahren braucht.
#
# ``CF_API_KEY`` haengt hier zusaetzlich dran, obwohl er keine Pack-Quelle ist
# und seit dem Review zu Task 5 auch nicht mehr geschrieben wird: Altbestand
# aus der Zeit davor soll beim naechsten Setzen eines Packs aus der
# ``game_config`` verschwinden. Der Betreiber-Key gehoert ausschliesslich in
# die Container-ENV (``services/traefik.build_container_config``) — in der
# ``game_config`` ginge er ueber ``ServerResponse`` an jeden mit
# ``server.view`` und im Klartext ins Aktivitaetsprotokoll.
MODPACK_KEYS = (*mods_service.MODPACK_CONFIG_KEYS, "CF_API_KEY")


def _read_modpack(cfg: dict) -> dict:
    """Liest das gesetzte Pack aus einer bereits geparsten ``game_config``.

    Rein — kein DB-Zugriff, keine Nebenwirkung; ``cfg`` kommt von
    ``_game_config()``.
    """
    typ = str(cfg.get("TYPE") or DEFAULT_TYPE).upper()
    if typ == "MODRINTH":
        return {"source": "modrinth", "slug": cfg.get("MODRINTH_MODPACK"),
                "version_id": cfg.get("MODRINTH_VERSION")}
    if typ == "AUTO_CURSEFORGE":
        return {"source": "curseforge", "slug": cfg.get("CF_SLUG"),
                "version_id": cfg.get("CF_FILE_ID")}
    return {"source": None, "slug": None, "version_id": None}


def _apply_modpack(cfg: dict, source: str, slug: str, version_id: str | None) -> dict:
    """Liefert eine **neue** ``game_config`` mit gesetztem Pack.

    Rein: ``cfg`` bleibt unveraendert, es wird nichts geschrieben und nichts
    committet. Bewusst als eigene Funktion, damit die Umformung ohne
    Datenbankschreibvorgang geprueft werden kann (``check_mods_modpack.py``)
    — ein Test gegen einen echten Server wuerde sonst dessen Konfiguration
    umschreiben.

    ``CF_SET_LEVEL_FROM`` wird hier **nie** gesetzt: es ist der einzige
    Schalter, der eine vorhandene Welt durch die des Packs ersetzen wuerde.
    """
    name = (slug or "").strip()
    if not name:
        raise AppError("BAD_SLUG", "Kein Modpack angegeben", 422)
    version = (version_id or "").strip() or None

    neu = dict(cfg)
    for key in MODPACK_KEYS:
        neu.pop(key, None)

    if source == "modrinth":
        neu["TYPE"] = "MODRINTH"
        neu["MODRINTH_MODPACK"] = name
        if version:
            neu["MODRINTH_VERSION"] = version
    elif source == "curseforge":
        neu["TYPE"] = "AUTO_CURSEFORGE"
        neu["CF_SLUG"] = name
        if version:
            neu["CF_FILE_ID"] = version
        # Das Image laedt das Pack selbst und braucht dafuer den
        # CurseForge-Key des Betreibers. Der wird aber **nicht** hier in die
        # ``game_config`` geschrieben, sondern erst beim Bau des Containers
        # aus der Backend-Umgebung in die Container-ENV gesetzt
        # (``services/traefik.build_container_config``). Grund: die
        # ``game_config`` geht als Rohstring ueber ``ServerResponse`` an jeden
        # mit ``server.view`` und landet im Klartext im Aktivitaetsprotokoll —
        # ein Fremdanbieter-Zugang des Betreibers hat dort nichts zu suchen.
        #
        # Die Pruefung bleibt trotzdem hier: ohne Key scheitert sonst erst der
        # Start des Containers, nicht der Request.
        if not os.environ.get("CURSEFORGE_API_KEY", "").strip():
            raise AppError(
                "NO_CF_KEY",
                "Kein CurseForge-API-Key konfiguriert (CURSEFORGE_API_KEY in .env)",
                409,
            )
    else:
        raise AppError("UNKNOWN_SOURCE", f"Unbekannte Quelle: {source}", 400)

    return neu


class ModpackRequest(BaseModel):
    source: str
    slug: str
    version_id: str | None = None


@router.get("/modpacks")
async def current_modpack(
    org_id: int,
    server_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Aktuell gesetztes Pack, aus der game_config gelesen."""
    await _check_perm_async(db, user, membership, "mod.view")
    server = await _load_server(db, org_id, server_id)
    return _read_modpack(_game_config(server))


@router.post("/modpacks")
async def set_modpack(
    org_id: int,
    server_id: int,
    payload: ModpackRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Setzt ein Modpack ueber Container-ENV.

    Wirkt erst nach einem **Recreate** — Container-ENV wird beim Erzeugen des
    Containers festgeschrieben. Die vorhandene Welt bleibt erhalten: das Image
    entfernt Weltdaten nie automatisch, und ``CF_SET_LEVEL_FROM`` wird in
    ``_apply_modpack()`` bewusst **nicht** gesetzt, sonst ersetzte ein Pack
    die Welt durch die eigene.
    """
    await _check_perm_async(db, user, membership, "mod.manage")
    server = await _load_server(db, org_id, server_id)

    cfg = _apply_modpack(
        dict(_game_config(server)), payload.source, payload.slug, payload.version_id
    )
    # ``servers.game_config`` ist eine Text-Spalte, kein JSON-Typ — genau wie
    # in ``api/containers.py`` muss beim Schreiben ``json.dumps`` stehen,
    # sonst landet die Repraesentation eines Dicts in der Spalte.
    server.game_config = json.dumps(cfg)
    await db.commit()

    await log_activity(db, user_id=user.id, org_id=org_id, action="server.modpack.set",
                       details={"server_id": server_id, "source": payload.source,
                                "slug": payload.slug})
    return {
        "message": "Modpack gesetzt. Der Server muss neu erstellt werden "
                   "(Recreate); der erste Start laedt das Pack und dauert einige Minuten.",
        "needs_recreate": True,
    }


@router.delete("/modpacks")
async def clear_modpack(
    org_id: int,
    server_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
):
    """Entfernt das gesetzte Pack und stellt den Standard-Typ wieder her.

    Der **einzige** Weg zurueck: seit der Konfig-Tab ``TYPE`` bei aktivem
    Pack sperrt und ``api/containers.update_server()`` ihn zusaetzlich
    bewahrt, laesst sich ein Modpack-Server sonst nicht mehr verlassen. Die
    Sperre verhindert das *versehentliche* Zuruecksetzen auf Paper — den
    absichtlichen Weg muss es dennoch geben, und er gehoert hierher, wo die
    Folgen im Modpack-Tab erklaert stehen.

    **Die Welt bleibt liegen.** Weltdaten werden nie angefasst; sie wurden
    aber von den Mods des Packs erzeugt und sind ohne diese Mods in aller
    Regel nicht mehr sinnvoll ladbar. Das ist eine Entscheidung des Nutzers,
    keine, die dieser Endpunkt ihm abnimmt — der Modpack-Tab fragt vorher.
    """
    await _check_perm_async(db, user, membership, "mod.manage")
    server = await _load_server(db, org_id, server_id)

    cfg = dict(_game_config(server))
    vorher = _read_modpack(cfg)
    if not vorher["source"]:
        raise AppError("NO_MODPACK", "Fuer diesen Server ist kein Modpack gesetzt", 400)

    for key in MODPACK_KEYS:
        cfg.pop(key, None)
    cfg["TYPE"] = DEFAULT_TYPE
    # ``VERSION`` gehoerte dem Pack — der Template-Default ist die einzige
    # ehrliche Antwort. Eine mitgeschleppte Pack-Version wuerde einen
    # Paper-Server auf eine Fassung festnageln, die nie dazu gehoerte.
    cfg["VERSION"] = "LATEST"
    # Text-Spalte, kein JSON-Typ — json.dumps ist Pflicht (wie in set_modpack).
    server.game_config = json.dumps(cfg)
    await db.commit()

    await log_activity(db, user_id=user.id, org_id=org_id, action="server.modpack.clear",
                       details={"server_id": server_id, "source": vorher["source"],
                                "slug": vorher["slug"]})
    return {
        "message": f"Modpack entfernt, Servertyp zurueck auf {DEFAULT_TYPE}. Der Server "
                   "muss neu erstellt werden (Recreate). Die vorhandene Welt bleibt "
                   "liegen, laesst sich ohne die Mods des Packs aber meist nicht laden.",
        "needs_recreate": True,
    }
