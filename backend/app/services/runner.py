"""Service-Logik für den python_runner-Template.

Verantwortlich für:
- Subdomain-Generierung (`<token>.<servicename>.<base-domain>`)
- Traefik-Labels für HTTP-Routing auf den webhook_port
- Datei-Sync ins Container-Volume `/app/`
- Aufbau des Container-Start-Commands (inkl. optionalem `pip install -r requirements.txt`)
- Aufbau der finalen Environment für den Container

Bewusst getrennt von services/traefik.py, damit Änderungen an Game-Server-Routing
(mc-router etc.) den Runner nicht treffen — siehe ADR 0001.
"""

from __future__ import annotations

import logging
import random
import re
import shlex
import string
from typing import Any, Iterable

from app.core.config import settings
from app.models.runner import RunnerConfig, RunnerEnv, RunnerFile
from app.services.docker import write_file_in_container
from app.services.traefik import BASE_DOMAIN, SERVER_ROUTER_PRIORITY, is_reserved_domain

logger = logging.getLogger(__name__)

# Reservierter Dateiname: wird beim Start automatisch via pip installiert
REQUIREMENTS_FILENAME = "requirements.txt"

# Wurzel-Verzeichnis im Container, in das alle Dateien synchronisiert werden
APP_DIR = "/app"

# Pip-Cache liegt im selben Volume, überlebt aber Container-Neustarts
PIP_CACHE_DIR = "/app/.cache/pip"

# Erlaubt Token: a-z0-9, 4–32 Zeichen
_TOKEN_CHARS = string.ascii_lowercase + string.digits

# Sanitizer für Servicename in der Subdomain (a-z0-9- erlaubt)
_NAME_SANITIZE_RE = re.compile(r"[^a-z0-9-]")

# Erlaubte Dateinamen im Code-Tab — verhindert Path-Traversal
_FILENAME_RE = re.compile(r"^[A-Za-z0-9_./-]+$")


def generate_subdomain_token(length: int = 6) -> str:
    """Zufälliger Subdomain-Token (lowercase + Ziffern).

    6 Zeichen ⇒ ~2 Mrd. Kombinationen. Kollisions-Check macht der Aufrufer
    durch DB-Query auf Server.domain.
    """
    return "".join(random.choices(_TOKEN_CHARS, k=length))


def sanitize_service_name(name: str) -> str:
    """Servicename in DNS-tauglichen Subdomain-Anteil umwandeln.

    - Lowercase
    - Spaces/Underscores → Bindestrich
    - alles andere außer a-z0-9- entfernen
    - keine führenden/abschließenden Bindestriche
    - leerer Rückgabewert ⇒ Platzhalter "svc"
    """
    s = name.strip().lower().replace(" ", "-").replace("_", "-")
    s = _NAME_SANITIZE_RE.sub("", s)
    s = s.strip("-")
    return s or "svc"


def build_subdomain(service_name: str, token: str) -> str:
    """Vollständige Subdomain `<token>.<service>.<base-domain>` zusammensetzen."""
    return f"{token}.{sanitize_service_name(service_name)}.{BASE_DOMAIN}"


def is_valid_filename(name: str) -> bool:
    """Prüft Dateinamen für den Code-Tab.

    Verbietet absolute Pfade, `..`, Backslashes und Sonderzeichen, damit der
    Sync ins Container-Volume nicht außerhalb von `/app/` schreiben kann.
    """
    if not name or len(name) > 255:
        return False
    if name.startswith("/") or name.startswith(".."):
        return False
    if "/.." in name or "\\" in name:
        return False
    return bool(_FILENAME_RE.match(name))


def build_traefik_labels(
    server_id: int,
    domain: str,
    webhook_port: int,
) -> dict[str, str]:
    """Traefik-HTTP-Labels für den Runner-Container.

    Eindeutiger Router-/Service-Name pro Server (`runner-<id>`), damit es bei
    mehreren Runnern keine Kollisionen gibt — der Servicename allein wäre
    nicht eindeutig (zwei Orgs könnten denselben Namen vergeben).
    """
    if is_reserved_domain(domain):
        logger.warning("Domain %s ist reserviert — kein Routing für Runner %s", domain, server_id)
        return {"traefik.enable": "false"}

    name = f"runner-{server_id}"
    network = settings.traefik_network
    entrypoint = settings.traefik_entrypoint

    labels: dict[str, str] = {
        "traefik.enable": "true",
        "nexus.traefik": "true",  # Kennzeichen für den optionalen Traefik-Constraint (services/traefik.py)
        "traefik.docker.network": network,
        f"traefik.http.routers.{name}.rule": f"Host(`{domain}`)",
        f"traefik.http.routers.{name}.entrypoints": entrypoint,
        f"traefik.http.routers.{name}.tls.certresolver": settings.traefik_certresolver,
        f"traefik.http.routers.{name}.priority": str(SERVER_ROUTER_PRIORITY),
        f"traefik.http.services.{name}.loadbalancer.server.port": str(webhook_port),
    }
    return labels


def build_environment(
    template_env: dict[str, str],
    runner_envs: Iterable[RunnerEnv],
    config: RunnerConfig,
) -> dict[str, str]:
    """Finale ENV-Map für den Container zusammenbauen.

    Reihenfolge (spätere überschreiben frühere):
    1. Template-Defaults (PYTHONUNBUFFERED, …)
    2. Runner-Config-Felder als ENV (ENTRYPOINT, RUN_MODE, …) — falls Scripte sie lesen wollen
    3. User-ENVs aus runner_envs (gewinnen immer)
    """
    env: dict[str, str] = dict(template_env)
    env["ENTRYPOINT"] = config.entrypoint
    env["RUN_MODE"] = config.run_mode
    env["WEBHOOK_PORT"] = str(config.webhook_port)
    for e in runner_envs:
        env[e.key] = e.value
    return env


def build_entry_command(
    config: RunnerConfig,
    files: Iterable[RunnerFile],
) -> list[str]:
    """Container-Command-Liste für `docker run` aufbauen.

    Logik:
    - Wenn pip_install aktiv UND eine aktivierte requirements.txt existiert:
        sh -c "pip install --cache-dir … -r /app/requirements.txt && exec python -u /app/<entrypoint>"
    - Sonst:
        python -u /app/<entrypoint>

    Im oneshot-Modus wird derselbe Command genutzt — der Container endet
    automatisch, wenn das Script terminiert. `auto_restart` steuert dann nur
    bei Crash (siehe build_restart_policy).
    """
    has_requirements = any(
        f.enabled and f.name == REQUIREMENTS_FILENAME for f in files
    )
    entry_path = f"{APP_DIR}/{config.entrypoint}"

    if config.pip_install and has_requirements:
        # shlex.quote auf entrypoint, falls jemand komische Pfade einträgt
        cmd = (
            f"pip install --cache-dir {PIP_CACHE_DIR} "
            f"-r {APP_DIR}/{REQUIREMENTS_FILENAME} "
            f"&& exec python -u {shlex.quote(entry_path)}"
        )
        return ["sh", "-c", cmd]

    return ["python", "-u", entry_path]


def build_restart_policy(config: RunnerConfig) -> dict[str, str]:
    """Docker-Restart-Policy aus der Runner-Konfiguration ableiten.

    - daemon + auto_restart  → unless-stopped (überlebt Reboots, Crashes)
    - daemon ohne auto_restart → "no"
    - oneshot                 → "no" (selbst bei Crash kein Restart)
    """
    if config.run_mode == "daemon" and config.auto_restart:
        return {"Name": "unless-stopped"}
    return {"Name": "no"}


def build_container_config(
    template: dict[str, Any],
    server_id: int,
    server_name: str,
    domain: str,
    config: RunnerConfig,
    runner_envs: Iterable[RunnerEnv],
    files: Iterable[RunnerFile],
    cpu_limit: int,
    ram_limit_mb: int,
) -> dict[str, Any]:
    """Komplette Container-Konfiguration für einen Python-Runner zusammenbauen.

    Gibt die gleiche Struktur zurück wie services/traefik.build_container_config,
    damit services/docker.create_container() unverändert genutzt werden kann.
    """
    safe_name = sanitize_service_name(server_name)
    container_name = f"nexus-runner-{server_id}-{safe_name}"

    # Volume nur für /app — pip-Cache liegt im gleichen Volume unter .cache/
    volumes = {f"nexus-runner-{server_id}-data": {"bind": APP_DIR, "mode": "rw"}}

    runner_envs_list = list(runner_envs)
    files_list = list(files)

    return {
        "image": template["image"],
        "name": container_name,
        "environment": build_environment(template.get("environment", {}), runner_envs_list, config),
        "ports": {},  # kein Host-Port-Mapping — Traefik routet intern via Docker-Netzwerk
        "labels": build_traefik_labels(server_id, domain, config.webhook_port),
        "volumes": volumes,
        "cpu_count": cpu_limit,
        "mem_limit": f"{ram_limit_mb}m",
        "restart_policy": build_restart_policy(config),
        "command": build_entry_command(config, files_list),
        "detach": True,
        "network": settings.traefik_network,
        "working_dir": APP_DIR,
        # stdin_open=True ist Pflicht für die Console-mit-Eingabe-Funktion
        # (input()-Prompts, einfache REPL-Interaktion). Ohne das hat der
        # Container kein offenes stdin und Skripte mit sys.stdin liefern EOF.
        "stdin_open": True,
        "tty": False,
        # tini als PID 1: Ein Skript ohne eigenen Signal-Handler ignorierte SIGTERM
        # (PID-1-Regel) — jeder Stopp, Neustart und „Apply & Restart“ dauerte 30 s.
        "init": True,
    }


def sync_files_to_container(container_id: str, files: Iterable[RunnerFile]) -> tuple[int, list[str]]:
    """Aktivierte Dateien ins Container-Volume `/app/` schreiben.

    Deaktivierte Dateien werden NICHT geschrieben (existieren also nicht
    im Container). Der Aufrufer ist verantwortlich, vorher veraltete Dateien
    zu entfernen, falls eine Datei von enabled=True auf False gewechselt ist
    — siehe `cleanup_disabled_files`.

    Returns:
        (erfolgreich_geschriebene_anzahl, fehler_liste)
    """
    written = 0
    errors: list[str] = []
    for f in files:
        if not f.enabled:
            continue
        if not is_valid_filename(f.name):
            errors.append(f"ungültiger Dateiname: {f.name!r}")
            continue
        target_path = f"{APP_DIR}/{f.name}"
        ok = write_file_in_container(container_id, target_path, f.content, is_base64=False)
        if ok:
            written += 1
        else:
            errors.append(f"Schreibfehler bei {f.name!r}")
            logger.warning("sync_files: konnte %s nicht schreiben (container %s)", f.name, container_id[:12])
    return written, errors


def cleanup_disabled_files(container_id: str, files: Iterable[RunnerFile]) -> int:
    """Deaktivierte Dateien aus dem Container-Volume entfernen.

    Wird beim Apply aufgerufen, damit ein "vom enabled auf disabled gesetztes"
    Script wirklich nicht mehr ausgeführt wird (sonst läge die alte Version
    weiterhin im Volume).
    """
    from app.services.docker import docker_client
    from docker.errors import DockerException, NotFound

    removed = 0
    with docker_client() as client:
        try:
            container = client.containers.get(container_id)
        except (NotFound, DockerException):
            return 0
        for f in files:
            if f.enabled or not is_valid_filename(f.name):
                continue
            target = f"{APP_DIR}/{f.name}"
            # -f damit kein Fehler wenn Datei nicht existiert
            result = container.exec_run(["rm", "-f", target])
            if result.exit_code == 0:
                removed += 1
    return removed
