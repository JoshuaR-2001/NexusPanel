"""Docker-Service: Container erstellen, starten, stoppen, löschen."""

import logging
import shlex
from contextlib import contextmanager
from typing import Any, Generator

from datetime import datetime, timezone

import docker
from docker.errors import DockerException, NotFound

from app.core.config import settings
from app.services import expected_stops

logger = logging.getLogger(__name__)


# ── Multi-Node ──────────────────────────────────────────────────────
#
# Jeder Docker-Aufruf kann auf einen entfernten Node zielen. `base_url=None`
# heißt „lokaler Docker“ (DOCKER_HOST, also der Socket-Proxy des Masters) —
# das ist das Verhalten vor dem Multi-Node-Umbau und bleibt der Default.
# Für entfernte Nodes liefert `docker_url(node_id)` die Adresse der festen
# Weiterleitung im `wg`-Dienst (siehe docs: Multi-Node-Design).

REMOTE_TIMEOUT = 30  # Sekunden; Tunnel weg → schnell scheitern statt hängen

_local_node_id: int | None = None


def set_local_node_id(node_id: int | None) -> None:
    """Vom Start (`ensure_local_node`) gesetzt; spart die DB-Abfrage je Aufruf."""
    global _local_node_id
    _local_node_id = node_id


def _lookup_local_node_id() -> int | None:
    """Rückfallebene, falls der Cache (z. B. in Tests) nicht gesetzt ist."""
    from sqlalchemy import text

    from app.models.base import get_sync_engine

    try:
        with get_sync_engine().connect() as conn:
            row = conn.execute(text("SELECT id FROM nodes WHERE is_local = 1 ORDER BY id LIMIT 1")).first()
            return int(row[0]) if row else None
    except Exception as e:  # Tabelle fehlt o. Ä. — dann gibt es nur den lokalen Docker
        logger.debug("Lokalen Node nicht ermittelbar: %s", e)
        return None


def docker_url(node_id: int | None) -> str | None:
    """Docker-Adresse für einen Node. None = lokaler Docker."""
    global _local_node_id
    if node_id is None:
        return None
    if _local_node_id is None:
        _local_node_id = _lookup_local_node_id()
    if node_id == _local_node_id:
        return None
    return f"tcp://{settings.wg_proxy_host}:{settings.wg_docker_port_base + int(node_id)}"


# API-Version je Docker-Adresse (None = lokal). Ohne feste Version fragt docker-py
# bei jedem neuen Client `/version` ab. Gilt bis zum Backend-Neustart.
# shortcut: nach einem Docker-Downgrade auf einem Node bleibt die alte (zu neue)
# Version gemerkt, bis das Backend neu startet.
_api_versions: dict[str | None, str] = {}


def _make_client(base_url: str | None) -> docker.DockerClient:
    version = _api_versions.get(base_url)  # None → docker-py handelt aus
    if base_url is None:
        client = docker.from_env(version=version)
    else:
        client = docker.DockerClient(base_url=base_url, timeout=REMOTE_TIMEOUT, version=version)
    _api_versions[base_url] = client.api.api_version
    return client


def get_docker_client(base_url: str | None = None) -> docker.DockerClient:
    """Docker-Client erstellen.

    Direkter Aufruf — der Aufrufer ist verantwortlich für `client.close()`.
    Innerhalb dieses Moduls bevorzugt `docker_client()` als Context-Manager
    nutzen, der das Close auch bei Exceptions garantiert und Close-Fehler
    schluckt, damit sie keine ursprüngliche Exception überschreiben.
    """
    return _make_client(base_url)


@contextmanager
def docker_client(base_url: str | None = None) -> Generator[docker.DockerClient, None, None]:
    """Context-Manager für Docker-Client mit garantiertem Close."""
    client = _make_client(base_url)
    try:
        yield client
    finally:
        try:
            client.close()
        except Exception as e:
            # Close-Fehler dürfen die ursprüngliche Exception nicht maskieren.
            logger.debug("docker_client close fehlgeschlagen: %s", e)


# Container-Name je Container-ID (nur lokal): Der Name gehört zur ID; wird der Container
# neu erstellt, kommt eine neue ID. Entfernte Nodes werden weiter abgefragt — dort zählt
# die IP, und die vergibt Docker bei jedem Start neu.
# shortcut: ein von Hand per `docker rename` umbenannter Container behält den alten Namen
# bis zum Backend-Neustart; das Panel selbst benennt nie um.
_rcon_names: dict[str, str] = {}


def rcon_endpoint(container_id: str, node_id: int | None) -> tuple[str, str | None, tuple[str, int] | None]:
    """(host, base_url, proxy) für den Befehlskanal eines Containers.

    Lokal: Container-Name im gemeinsamen Docker-Netz, kein Proxy (wie bisher).
    Entfernt: IP des Containers im Spiele-Netz des Nodes; erreichbar nur über
    den SOCKS5-Dienst des `wg`-Dienstes.
    """
    base_url = docker_url(node_id)
    if base_url is None and container_id in _rcon_names:
        return _rcon_names[container_id], None, None
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
        except Exception:
            return container_id[:12], base_url, None
        if base_url is None:
            if len(_rcon_names) >= 1000:  # neu erstellte Container hinterlassen alte IDs
                _rcon_names.clear()
            _rcon_names[container_id] = container.name
            return container.name, None, None
        networks = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
        # Die IP meldet der entfernte Node. Nur Adressen aus SEINEM Spiele-Netz
        # annehmen — sonst könnte ein übernommener Node das Backend auf einen
        # anderen Node (oder sonstwohin) zeigen lassen.
        import ipaddress

        subnet = ipaddress.ip_network(settings.wg_node_subnet_template.format(id=int(node_id)))
        for net in networks.values():
            try:
                if ipaddress.ip_address(net.get("IPAddress") or "") in subnet:
                    return net["IPAddress"], base_url, (settings.wg_proxy_host, settings.wg_socks_port)
            except ValueError:
                continue
        raise RuntimeError("Container hat keine Adresse im Spiele-Netz seines Nodes")


# ── Sicherheitsprofil für vom Panel erzeugte Container ──────────────
#
# Die Panel-Dienste selbst laufen seit K4 mit `cap_drop: ALL` und
# `no-new-privileges`. Die per API erzeugten Game-Container hatten davon
# bis 2026-07-25 nichts: Root im Container mit dem vollen Docker-
# Standardsatz. Da ein Template sowohl ein frei wählbares Image als auch
# (über command_file) ein frei wählbares Startscript mitbringt, ist das
# mehr Vertrauen als nötig.
#
# Der Basissatz deckt das übliche Muster von Game-Server-Images ab:
# Entrypoint startet als Root, legt Verzeichnisse an, korrigiert
# Eigentümer und wechselt per su-exec/gosu auf einen unprivilegierten
# Nutzer. Dafür braucht es CHOWN/DAC_OVERRIDE/FOWNER/FSETID/SETGID/
# SETUID; KILL, damit das Entrypoint Kindprozesse beenden kann.
BASE_CAPABILITIES = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID")

# Aus dem Docker-Default bewusst entfernt:
#   NET_RAW      — Rohsockets (ARP-/Paket-Spoofing im Docker-Netz)
#   MKNOD        — Gerätedateien anlegen
#   SYS_CHROOT   — chroot()
#   SETPCAP      — Capabilities im eigenen Prozessbaum umhängen
#   SETFCAP      — Datei-Capabilities setzen
#   AUDIT_WRITE  — ins Kernel-Audit-Log schreiben
# NET_BIND_SERVICE vergibt build_container_config nur, wenn das Template
# tatsächlich einen Port unter 1024 veröffentlicht.
DEFAULT_SECURITY_OPT = ("no-new-privileges:true",)


class ImageUnavailable(Exception):
    """Das Image liegt nicht auf dem Node und lässt sich nicht aus einer Registry laden."""

    def __init__(self, image: str):
        self.image = image
        super().__init__(
            f"Das Image {image} ist auf diesem Node nicht vorhanden und lässt sich nicht laden. "
            "Lokal gebaute Images (nexus/…) einmal je Node bauen: ./install.sh images"
        )


# Label-Präfixe, die nur das Panel vergibt (services/traefik.generate_labels,
# services/runner.build_traefik_labels). Docker vererbt die LABELs eines Images an
# den Container — ein Template-Image mit `traefik.http.routers.x.rule=Host(<Panel-
# Domain>)` oder `mc-router.host=<fremde Adresse>` würde so den Verkehr des Panels
# bzw. eines fremden Servers übernehmen. Solche Images werden deshalb abgelehnt.
RESERVED_LABEL_PREFIXES = ("traefik.", "mc-router.")


class ImageLabelsRejected(Exception):
    """Das Image bringt Routing-Labels mit, die nur das Panel setzen darf."""

    def __init__(self, image: str, labels: list[str]):
        self.image = image
        self.labels = labels
        super().__init__(
            f"Das Image {image} trägt Routing-Labels ({', '.join(labels)}). Traefik und mc-router "
            "würden damit fremden Verkehr an diesen Container leiten — das Panel lehnt das Image ab."
        )


def reserved_image_labels(labels: dict[str, str] | None) -> list[str]:
    """Die Labels eines Images, die mit einem reservierten Präfix beginnen (Groß-/Kleinschreibung egal)."""
    return sorted(k for k in (labels or {}) if k.lower().startswith(RESERVED_LABEL_PREFIXES))


def ensure_image(image: str, *, base_url: str | None = None) -> None:
    """Image auf dem Node bereitstellen (vorhanden lassen oder ziehen) und seine LABELs prüfen."""
    with docker_client(base_url) as client:
        try:
            img = client.images.get(image)
        except NotFound:
            # nexus/… wird je Node lokal gebaut. Nie ziehen: Der Name löst als
            # docker.io/nexus/… auf — ein fremdes Image gleichen Namens liefe sonst ungeprüft.
            if image.startswith("nexus/"):
                raise ImageUnavailable(image)
            try:
                img = client.images.pull(image)
            except DockerException as exc:
                raise ImageUnavailable(image) from exc
        bad = reserved_image_labels(((getattr(img, "attrs", None) or {}).get("Config") or {}).get("Labels"))
        if bad:
            raise ImageLabelsRejected(image, bad)


def create_container(config: dict[str, Any], *, base_url: str | None = None) -> str:
    """Container erstellen und Container-ID zurückgeben."""
    ensure_image(config["image"], base_url=base_url)
    with docker_client(base_url) as client:
        # Netzwerk vorbereiten
        network = config.pop("network", None)

        # Port-Bindings aufbauen: {container_port/proto: host_port}
        # Mit `port_binds` kann ein Template ein Bind-Interface je Port
        # vorgeben (z. B. RCON auf 127.0.0.1). docker-py erwartet dafür ein
        # (ip, port)-Tupel; ohne Angabe bleibt es bei 0.0.0.0.
        raw_ports = config.get("ports", {})
        raw_binds = config.get("port_binds", {}) or {}
        port_bindings: dict[str, Any] = {}
        for container_port, host_port in raw_ports.items():
            if host_port is None:
                continue
            bind_ip = raw_binds.get(container_port)
            port_bindings[container_port] = (bind_ip, host_port) if bind_ip else host_port

        # Container erstellen — bei Netzwerk direkt verbinden
        create_kwargs: dict[str, Any] = {
            "image": config["image"],
            "name": config.get("name"),
            "environment": config.get("environment", {}),
            "labels": config.get("labels", {}),
            "volumes": config.get("volumes", {}),
            # `cpu_count` ist ein reines Windows-Feld — unter Linux galt das
            # CPU-Limit bis 2026-11 schlicht nicht. `nano_cpus` wirkt (CFS-Quota).
            "nano_cpus": int(float(config.get("cpu_count", 1) or 1) * 1_000_000_000),
            "mem_limit": config.get("mem_limit", "2g"),
            "restart_policy": config.get("restart_policy", {"Name": "unless-stopped"}),
            "detach": True,
        }
        # Sicherheitsprofil. Die Defaults hier sind die Rückfallebene für
        # Aufrufer, die die Felder nicht selbst setzen — auch dann soll
        # gehärtet werden statt stillschweigend der Docker-Standardsatz
        # zu gelten.
        create_kwargs["cap_drop"] = config.get("cap_drop") or ["ALL"]
        create_kwargs["cap_add"] = config.get("cap_add") or list(BASE_CAPABILITIES)
        create_kwargs["security_opt"] = config.get("security_opt") or list(
            DEFAULT_SECURITY_OPT
        )
        if port_bindings:
            create_kwargs["ports"] = port_bindings
        if network:
            create_kwargs["network"] = network
        # Optional weitergereichte Felder. Vorher wurden command/working_dir/
        # stdin_open ignoriert — der python_runner braucht aber alle drei,
        # damit das Skript überhaupt läuft (command), in /app läuft (working_dir)
        # und die Console mit stdin attachen kann (stdin_open).
        if "command" in config and config["command"] is not None:
            create_kwargs["command"] = config["command"]
        # entrypoint: Templates mit command_template ersetzen das Image-
        # Entrypoint (z. B. space_engineers: eigenes Startscript via sh -c).
        if "entrypoint" in config and config["entrypoint"] is not None:
            create_kwargs["entrypoint"] = config["entrypoint"]
        if "working_dir" in config and config["working_dir"]:
            create_kwargs["working_dir"] = config["working_dir"]
        if config.get("stdin_open"):
            create_kwargs["stdin_open"] = True
        if config.get("tty"):
            create_kwargs["tty"] = True
        if config.get("init"):
            create_kwargs["init"] = True

        container = client.containers.create(**create_kwargs)
        return container.id


# Konfigurationsdateien, die die Spiel-Tabs per get_archive lesen (INI, JSON,
# cfg, Sidecar), sind einige KiB groß. Ohne Deckel zog eine Riesendatei am
# festen Pfad das gesamte Archiv in den Speicher des einen Backend-Prozesses.
CONFIG_FILE_MAX_BYTES = 4 * 1024 * 1024


def read_container_file(container, path: str, *, max_bytes: int = CONFIG_FILE_MAX_BYTES) -> bytes | None:
    """Eine einzelne Datei aus dem Container lesen (auch gestoppt). None, wenn es sie nicht gibt.

    Bricht den Archiv-Stream ab, sobald mehr als `max_bytes` (plus Tar-Kopf)
    übertragen wurden — der Rest wird nie gepuffert. Wirft dann AppError 413.
    """
    import io
    import tarfile

    from app.core.errors import AppError

    try:
        bits, _ = container.get_archive(path)
    except NotFound:
        return None
    buf = io.BytesIO()
    limit = max_bytes + 10 * 1024  # Tar-Kopf und Blockauffüllung
    for chunk in bits:
        buf.write(chunk)
        if buf.tell() > limit:
            raise AppError(
                "FILE_TOO_LARGE",
                f"Die Datei {path} ist größer als {max_bytes // (1024 * 1024)} MiB und wird nicht gelesen",
                413,
            )
    buf.seek(0)
    with tarfile.open(fileobj=buf, mode="r|") as tar:
        for member in tar:
            if not member.isfile():
                continue
            f = tar.extractfile(member)
            return f.read() if f is not None else None
    return None


def panel_status(container) -> str | None:
    """Docker-Zustand → Serverstatus. `None`: gerade nicht eindeutig (Docker startet ihn neu).

    Läuft der Container, aber sein Healthcheck steht noch auf „starting“, ist der
    Server noch nicht beitretbar (Minecraft: bis zu ~40 s) → „starting“.
    """
    health = ((getattr(container, "attrs", None) or {}).get("State") or {}).get("Health") or {}
    return _panel_state(container.status, health.get("Status"))


def panel_status_from_list(entry: dict) -> str | None:
    """`panel_status` für einen Eintrag der Container-Liste (`client.api.containers`).

    Die Liste trägt `Health` erst ab API 1.52; ältere Nodes nennen den Healthcheck nur
    im Statustext („Up 5 seconds (health: starting)“).
    """
    health = (entry.get("Health") or {}).get("Status")
    if health is None and "(health: starting)" in (entry.get("Status") or ""):
        health = "starting"
    return _panel_state(entry.get("State"), health)


def _panel_state(state: str | None, health: str | None) -> str | None:
    if state == "running":
        return "starting" if health == "starting" else "running"
    if state == "restarting":
        return None
    return "stopped"


def get_panel_status(container_id: str, *, base_url: str | None = None) -> str | None:
    """`panel_status` für eine Container-ID. Docker nicht auskunftsfähig → `None`."""
    try:
        with docker_client(base_url) as client:
            return panel_status(client.containers.get(container_id))
    except NotFound:
        return "stopped"
    except DockerException:
        return None


def start_container(container_id: str, *, base_url: str | None = None) -> bool:
    """Container starten."""
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            container.start()
            return True
        except (NotFound, DockerException):
            return False


# Nach einem Stopp-Befehl (rcon.stop_command) speichert der Server gerade —
# dann länger warten, bevor Docker hart beendet.
STOP_TIMEOUT = 30
STOP_TIMEOUT_GRACEFUL = 120


def stop_container(container_id: str, *, base_url: str | None = None, timeout: int = STOP_TIMEOUT) -> bool:
    """Container stoppen.

    Die Vormerkung passiert **vor** dem Stopp: das `die`-Ereignis kann sonst
    schneller im Listener sein als die Markierung, und der Absturzmelder würde
    den eigenen Stopp melden.
    """
    expected_stops.mark_expected(container_id)
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            container.stop(timeout=timeout)
            return True
        except (NotFound, DockerException):
            return False


def restart_container(container_id: str, *, base_url: str | None = None, timeout: int = STOP_TIMEOUT) -> bool:
    """Container neustarten."""
    expected_stops.mark_expected(container_id)
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            container.restart(timeout=timeout)
            return True
        except (NotFound, DockerException):
            return False


def remove_container(container_id: str, *, base_url: str | None = None) -> bool:
    """Container löschen (force)."""
    expected_stops.mark_expected(container_id)
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            container.remove(force=True, v=True)
            return True
        except (NotFound, DockerException):
            return False


def get_container_volume_mounts(container_id: str, *, base_url: str | None = None) -> dict[str, str]:
    """Named-Volume-Mounts eines Containers auslesen.

    Returns: {container_pfad: volume_name} — nur Mounts vom Typ "volume",
    Bind-Mounts werden ignoriert. Für Recreate: der neue Container soll
    dieselben Volumes am selben Pfad mounten (Save-Erhalt).
    """
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
        except (NotFound, DockerException):
            return {}
        mounts: dict[str, str] = {}
        for mount in container.attrs.get("Mounts", []):
            if mount.get("Type") == "volume" and mount.get("Name") and mount.get("Destination"):
                mounts[mount["Destination"]] = mount["Name"]
        return mounts


def get_container_status(container_id: str, *, base_url: str | None = None) -> str:
    """Container-Status abfragen."""
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            return container.status  # running, exited, paused, etc.
        except NotFound:
            return "not_found"
        except DockerException:
            return "error"


def get_container_stats(
    container_id: str, *, base_url: str | None = None, cpu_limit: float | None = None
) -> dict[str, Any]:
    """Container-Statistiken abrufen (CPU, RAM).

    `cpu_percent` ist die Auslastung der ZUGEWIESENEN Kerne (`cpu_limit` des
    Servers; ohne Angabe das Docker-Limit des Containers, sonst alle Kerne des
    Hosts). `cpu_cores` sind die tatsächlich genutzten Kerne. Früher stand hier
    der Anteil am ganzen Host: ein Server, der seine 6 Kerne voll auslastete,
    zeigte auf einem 20-Kern-Rechner 30 %, und die Abrechnung hielt 0,3 Kerne fest.
    """
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            stats = container.stats(stream=False)

            cpu_delta = stats["cpu_stats"]["cpu_usage"]["total_usage"] - \
                stats["precpu_stats"]["cpu_usage"]["total_usage"]
            system_delta = stats["cpu_stats"]["system_cpu_usage"] - \
                stats["precpu_stats"]["system_cpu_usage"]
            num_cpus = stats["cpu_stats"].get("online_cpus") or 1
            cpu_cores = (cpu_delta / system_delta) * num_cpus if system_delta > 0 else 0.0
            limit = cpu_limit or (container.attrs.get("HostConfig", {}).get("NanoCpus") or 0) / 1e9 or num_cpus
            return _stats_values(stats, cpu_cores, limit, container.status)
        except (NotFound, DockerException, KeyError, ZeroDivisionError):
            return dict(_STATS_ERROR)


_STATS_ERROR = {"cpu_percent": 0, "cpu_cores": 0, "cpu_limit": 0,
                "memory_usage_mb": 0, "memory_limit_mb": 0, "status": "error"}


def _stats_values(stats: dict, cpu_cores: float, limit: float, status: str) -> dict[str, Any]:
    # Wie `docker stats`: ohne Dateicache, den der Kernel jederzeit freigibt
    # (cgroup v2: inactive_file, v1: total_inactive_file).
    mem = stats["memory_stats"]
    cache = mem.get("stats", {}).get("inactive_file", mem.get("stats", {}).get("total_inactive_file", 0))
    mem_usage = max(mem.get("usage", 0) - cache, 0)
    mem_limit = mem.get("limit", 0)
    return {
        "cpu_percent": round(cpu_cores / limit * 100.0, 2),
        "cpu_cores": round(cpu_cores, 3),
        "cpu_limit": round(limit, 2),
        "memory_usage_mb": round(mem_usage / 1024 / 1024, 1),
        "memory_limit_mb": round(mem_limit / 1024 / 1024, 1),
        "status": status,
    }


def get_container_stats_once(
    container_id: str, *, base_url: str | None = None, cpu_limit: float | None = None,
    previous: tuple[int, int] | None = None,
) -> tuple[dict[str, Any] | None, tuple[int, int] | None]:
    """Einzelmessung für den Live-Sampler: ein Abruf, kein `inspect`, keine Wartezeit.

    `get_container_stats` lässt Docker zwei Proben im Abstand von 1–2 s nehmen.
    Hier liefert Docker nur eine (`one_shot`, wenige ms); die CPU kommt aus dem
    Unterschied zu `previous`, den Rohzählern (CPU-Zeit Container, CPU-Zeit Host)
    der vorigen Messung desselben Containers. Rückgabe: (Werte wie bei
    `get_container_stats` oder None, neue Rohzähler). None heißt: noch kein
    CPU-Wert (erste Messung oder Zähler nach Neustart zurückgesetzt).
    Fehler wie bei `get_container_stats`: lauter Nullen mit `status: error`.
    """
    with docker_client(base_url) as client:
        try:
            stats = client.api.stats(container_id, stream=False, one_shot=True)
            # Fehlt bei einem Container, der nicht läuft (Docker liefert dann leere
            # Werte) — wie in get_container_stats wird das zu `status: error`.
            counters = (stats["cpu_stats"]["cpu_usage"]["total_usage"], stats["cpu_stats"]["system_cpu_usage"])
            if previous is None:
                return None, counters
            cpu_delta, system_delta = counters[0] - previous[0], counters[1] - previous[1]
            if cpu_delta < 0 or system_delta <= 0:
                return None, counters
            num_cpus = stats["cpu_stats"].get("online_cpus") or 1
            cpu_cores = cpu_delta / system_delta * num_cpus
            if not cpu_limit:
                nano = client.api.inspect_container(container_id).get("HostConfig", {}).get("NanoCpus") or 0
                cpu_limit = nano / 1e9
            # Nur ein laufender Container hat CPU-Zähler; pausieren kennt das Panel nicht.
            return _stats_values(stats, cpu_cores, cpu_limit or num_cpus, "running"), counters
        except (NotFound, DockerException, KeyError, ZeroDivisionError):
            return dict(_STATS_ERROR), None


def _put_archive_file(container, path: str, raw_bytes: bytes) -> bool:
    """Datei via Tar-Stream in einen (auch gestoppten) Container schreiben.

    `put_archive` funktioniert unabhängig vom Container-Status — Voraussetzung
    nur, dass der Container existiert. Wird genutzt, wenn `exec_run` nicht
    möglich ist (Container ist nicht running).
    """
    import io
    import tarfile
    import time

    parent = path.rsplit("/", 1)[0] or "/"
    filename = path.rsplit("/", 1)[1]

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name=filename)
        info.size = len(raw_bytes)
        info.mtime = int(time.time())
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(raw_bytes))
    buf.seek(0)

    # Bei nicht-existenten Zwischenverzeichnissen würde put_archive scheitern.
    # `/app` ist durch das Volume garantiert vorhanden; tiefere Pfade legen
    # wir per exec_run an, falls der Container läuft — sonst überlassen wir
    # das Tar (Tar enthält den Dateinamen relativ zum Zielverzeichnis).
    return container.put_archive(parent, buf.getvalue())


def write_file_in_container(container_id: str, path: str, content: str, is_base64: bool = False, *, base_url: str | None = None) -> bool:
    """Schreibt eine Datei in einen Container.

    Nutzt primär `exec_run` (mkdir -p + base64-decode), wenn der Container
    läuft. Bei gestoppten Containern fällt automatisch auf `put_archive`
    (Tar-Stream) zurück — exec_run würde sonst mit "Container not running"
    fehlschlagen. Notwendig u. a. für den python_runner-Workflow, in dem
    der Container vor dem ersten Apply absichtlich gestoppt bleibt.

    Args:
        container_id: Docker Container ID
        path: Ziel-Pfad im Container
        content: Dateiinhalt (normaler Text oder base64-encodiert)
        is_base64: Ob content base64-encodiert ist (fuer binare Dateien)
    """
    import base64 as _b64

    if is_base64:
        try:
            raw_bytes = _b64.b64decode(content)
        except Exception:
            return False
    else:
        raw_bytes = content.encode("utf-8")

    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            container.reload()
            is_running = container.status == "running"

            if is_running:
                # Verzeichnis sicherstellen — mkdir bekommt den Pfad direkt,
                # exec_run übergibt argv ohne Shell, keine Injection möglich.
                parent = path.rsplit("/", 1)[0] or "/"
                container.exec_run(["mkdir", "-p", parent])

                # Content geht via base64+Pipe in eine Shell — hier MUSS `path`
                # geshellquoted werden, sonst kann ein Angreifer, der die
                # Pfad-Validierung umgeht, per `$(…)` oder `;` beliebige Befehle
                # im Container ausführen.
                b64 = _b64.b64encode(raw_bytes).decode("ascii")
                quoted_path = shlex.quote(path)
                cmd = ["sh", "-c", f"echo {b64} | base64 -d > {quoted_path}"]
                result = container.exec_run(cmd)
                return result.exit_code == 0

            # Fallback: gestoppter Container ⇒ put_archive
            return _put_archive_file(container, path, raw_bytes)
        except (NotFound, DockerException) as e:
            logger.warning("write_file_in_container fehlgeschlagen für %s: %s", path, e)
            return False


def get_container_logs(
    container_id: str, tail: int = 200, *, base_url: str | None = None, since_start: bool = False
) -> str:
    """Container-Logs abrufen. `since_start`: nur Zeilen seit dem letzten Start."""
    with docker_client(base_url) as client:
        try:
            container = client.containers.get(container_id)
            kwargs: dict[str, Any] = {"tail": tail, "timestamps": True}
            if since_start:
                started = str(container.attrs.get("State", {}).get("StartedAt") or "")[:19]
                try:
                    kwargs["since"] = datetime.strptime(started, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                except ValueError:
                    pass
            logs = container.logs(**kwargs)
            return logs.decode("utf-8", errors="replace")
        except (NotFound, DockerException):
            return ""


# Ein Konsolenbefehl ist eine Zeile. Alles darüber ist entweder ein
# Versehen oder ein Versuch, mehrere Befehle unterzuschieben.
MAX_STDIN_COMMAND = 2000


def write_container_stdin(container_id: str, command: str, *, base_url: str | None = None) -> None:
    """Eine Befehlszeile in die Standardeingabe des Containers schreiben.

    Für Server ohne RCON: das Spiel liest seine Konsole von stdin. Der
    Container muss dafür mit ``stdin_open=True`` erzeugt worden sein.

    Bewusst **kein** ``docker exec``: das war K2 (Shell-RCE über die
    WS-Console, kombiniert mit gemountetem Docker-Socket = Host-RCE).
    Hier landet die Eingabe im bereits laufenden Spielprozess, es wird
    kein neuer Prozess und keine Shell gestartet.

    Zeilenumbrüche im Befehl werden entfernt — sonst könnte eine Eingabe
    mehrere Konsolenbefehle absetzen, was der Aufrufer nicht erwartet.
    """
    line = (command or "").replace("\r", " ").replace("\n", " ").strip()
    if not line:
        raise ValueError("Leerer Befehl")
    if len(line) > MAX_STDIN_COMMAND:
        raise ValueError(f"Befehl zu lang (max. {MAX_STDIN_COMMAND} Zeichen)")

    with docker_client(base_url) as client:
        container = client.containers.get(container_id)
        if not container.attrs.get("Config", {}).get("OpenStdin"):
            raise RuntimeError(
                "Der Container hat keine offene Standardeingabe. Das Template "
                "muss dafür run_mode 'attach' setzen und der Server neu "
                "erstellt werden (Recreate)."
            )
        socket = container.attach_socket(params={"stdin": 1, "stream": 1})
        try:
            # docker-py liefert je nach Transport ein Socket-Objekt oder
            # einen Wrapper mit ._sock. sendall() gibt es nur auf dem
            # echten Socket.
            raw = getattr(socket, "_sock", socket)
            raw.sendall((line + "\n").encode("utf-8"))
        finally:
            try:
                socket.close()
            except Exception:
                pass
