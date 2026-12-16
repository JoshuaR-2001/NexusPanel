"""Traefik-Label-Generator für Game-Server-Container."""

import json
import logging
import os
import random
import re
import string
from typing import Any

from app.core.config import settings
from app.services.docker import BASE_CAPABILITIES, DEFAULT_SECURITY_OPT

# Port-Bereich für automatische Zuweisung
AUTO_PORT_MIN = 25565
AUTO_PORT_MAX = 30000

logger = logging.getLogger(__name__)

# Erlaubte Basis-Domain für Subdomains — aus der .env (Settings), nicht
# hartcodiert, damit keine Betreiber-Domain ins Repo gelangt.
BASE_DOMAIN = settings.base_domain
SUBDOMAIN_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

# Feste, niedrige Priorität für Server-Router. Die Panel-Router stehen in der
# docker-compose.yml auf 1000/1100 — ein Server-Router kann sie so nie
# überstimmen, auch nicht mit einer überlangen Host-Regel (Traefik leitet die
# Standard-Priorität sonst aus der Regellänge ab).
SERVER_ROUTER_PRIORITY = 1

_DEFAULT_RESERVED_SUBDOMAINS = frozenset(
    {"panel", "www", "mail", "api", "admin", "traefik", "ns1", "ns2"}
)


def _normalize_domain(domain: str | None) -> str:
    return (domain or "").strip().lower().rstrip(".")


def reserved_subdomains() -> frozenset[str]:
    """Alle für Server gesperrten Subdomains (Standard + Konfiguration + Panel/ntfy).

    Wird bei jedem Aufruf aus den Settings gelesen, nicht beim Import.
    """
    reserved = set(_DEFAULT_RESERVED_SUBDOMAINS)
    for eintrag in (settings.reserved_subdomains or "").split(","):
        eintrag = eintrag.strip().lower()
        if eintrag:
            reserved.add(eintrag)
    suffix = f".{BASE_DOMAIN}"
    for eigene in (settings.nexus_domain, settings.ntfy_public_domain):
        eigene = _normalize_domain(eigene)
        if eigene.endswith(suffix) and len(eigene) > len(suffix):
            reserved.add(eigene[: -len(suffix)])
    return frozenset(reserved)


def is_reserved_domain(domain: str | None) -> bool:
    """True, wenn die Domain dem Panel/ntfy gehört oder gesperrt ist."""
    normalisiert = _normalize_domain(domain)
    if not normalisiert:
        return False
    for eigene in (settings.nexus_domain, settings.ntfy_public_domain):
        if _normalize_domain(eigene) == normalisiert:
            return True
    return any(normalisiert == f"{r}.{BASE_DOMAIN}" for r in reserved_subdomains())


def validate_subdomain(subdomain: str) -> str | None:
    """Subdomain validieren und vollständige Domain zurückgeben.

    Args:
        subdomain: Nur der Subdomain-Teil (z.B. 'meinserver') oder volle Domain

    Returns:
        Vollständige Domain oder None bei Fehler
    """
    subdomain = subdomain.strip().lower()

    # Falls volle Domain eingegeben wurde, Subdomain extrahieren
    if subdomain.endswith(f".{BASE_DOMAIN}"):
        subdomain = subdomain[: -(len(BASE_DOMAIN) + 1)]

    # Reservierte Subdomains
    if subdomain in reserved_subdomains():
        return None

    if not SUBDOMAIN_PATTERN.match(subdomain):
        return None

    return f"{subdomain}.{BASE_DOMAIN}"


def generate_random_subdomain() -> str:
    """Zufällige Subdomain generieren (z.B. 'sv-a3kx9m')."""
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"sv-{suffix}"


# Häufige Akzente und deutsche Umlaute werden übertragen statt weggeworfen —
# "Bäckerei Müller" soll zu "baeckerei-mueller" werden und nicht zu
# "b-ckerei-m-ller".
_NAME_TRANSLITERATION = str.maketrans(
    {
        "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
        "à": "a", "á": "a", "â": "a", "ã": "a", "å": "a",
        "è": "e", "é": "e", "ê": "e", "ë": "e",
        "ì": "i", "í": "i", "î": "i", "ï": "i",
        "ò": "o", "ó": "o", "ô": "o", "õ": "o", "ø": "o",
        "ù": "u", "ú": "u", "û": "u",
        "ñ": "n", "ç": "c", "ý": "y",
    }
)

# Docker erlaubt für Container- und Volume-Namen nur
# ``[a-zA-Z0-9][a-zA-Z0-9_.-]*``. Punkte wären demnach zulässig, werden hier
# aber trotzdem ersetzt: derselbe bereinigte Name landet in Traefik-Labels
# (``traefik.udp.routers.<name>.…``), und dort ist der Punkt das
# Trennzeichen — ein Servername wie „Server v1.2" würde das Label zerlegen.
_UNSAFE_NAME_CHARS = re.compile(r"[^a-z0-9]+")

SAFE_NAME_MAX_LENGTH = 40


def safe_resource_name(
    server_name: str,
    *,
    fallback: str = "server",
    max_length: int = SAFE_NAME_MAX_LENGTH,
) -> str:
    """Servernamen zu einem Docker- und Traefik-tauglichen Bezeichner machen.

    Die frühere Fassung ersetzte ausschließlich Leerzeichen und Unterstriche.
    Alles andere ging durch — und Docker weist einen Container-Namen mit
    Apostroph hart ab. Aufgefallen am 2026-07-26 an Server 54
    ("Garry's Mod Server"): ``nexus-s54-garry's-mod-server`` → 400, der
    Server ließ sich weder anlegen noch per Recreate reparieren.

    Der Rückgabewert ist immer als Namensbestandteil verwendbar: nur
    Kleinbuchstaben, Ziffern und einfache Bindestriche, ohne Bindestrich am
    Anfang oder Ende. Ein Name, von dem nichts übrig bleibt (nur Emoji, nur
    Satzzeichen), fällt auf ``fallback`` zurück — ein leerer Bestandteil
    würde sonst Doppel-Bindestriche erzeugen.
    """
    lowered = (server_name or "").lower().translate(_NAME_TRANSLITERATION)
    cleaned = _UNSAFE_NAME_CHARS.sub("-", lowered).strip("-")
    # Erst kürzen, dann erneut trimmen: der Schnitt kann mitten in einem
    # Bindestrich landen und den Namen sonst auf "-" enden lassen.
    cleaned = cleaned[:max_length].strip("-")
    return cleaned or fallback


def generate_labels(
    server_name: str,
    domain: str | None,
    port: int,
    routing: str = "tcp",
) -> dict[str, str]:
    """Traefik-Labels und mc-router-Labels für einen Container generieren.

    Args:
        server_name: Eindeutiger Name für den Router (sanitized)
        domain: Domain für den Server (optional)
        port: Container-Port
        routing: Routing-Typ (tcp, udp, http)

    Returns:
        Dict mit Labels
    """
    safe_name = safe_resource_name(server_name)
    labels: dict[str, str] = {"traefik.enable": "false"}

    if domain is None:
        return labels

    # Bestandsdaten (Recreate, Umzug) können eine inzwischen gesperrte Domain
    # tragen — dann kein Routing, statt das Panel zu überlagern.
    if is_reserved_domain(domain):
        logger.warning("Domain %s ist reserviert — kein Routing für %s", domain, safe_name)
        return labels

    if routing == "tcp":
        # Minecraft-artige Server: mc-router übernimmt das Routing
        # mc-router liest diese Labels automatisch via Docker-API
        labels["mc-router.host"] = domain
        labels["mc-router.port"] = str(port)
        labels["mc-router.network"] = settings.traefik_network
        return labels

    # Für HTTP/UDP weiterhin Traefik verwenden
    labels["traefik.enable"] = "true"
    # Panel-eigenes Kennzeichen für einen optionalen Traefik-Constraint
    # (`Label(\`nexus.traefik\`,\`true\`)`) — nur Container mit diesem Label
    # würde Traefik dann überhaupt ansehen. Ohne Constraint wirkungslos.
    labels["nexus.traefik"] = "true"
    network = settings.traefik_network
    entrypoint = settings.traefik_entrypoint
    labels["traefik.docker.network"] = network

    if routing == "http":
        prefix = f"traefik.http.routers.{safe_name}"
        labels[f"{prefix}.rule"] = f"Host(`{domain}`)"
        labels[f"{prefix}.entrypoints"] = entrypoint
        labels[f"{prefix}.tls.certresolver"] = settings.traefik_certresolver
        labels[f"{prefix}.priority"] = str(SERVER_ROUTER_PRIORITY)
        labels[f"traefik.http.services.{safe_name}.loadbalancer.server.port"] = str(port)

    elif routing == "udp":
        prefix = f"traefik.udp.routers.{safe_name}"
        labels[f"{prefix}.entrypoints"] = f"udp-{port}"
        labels[f"traefik.udp.services.{safe_name}.loadbalancer.server.port"] = str(port)

    return labels


def find_used_ports(servers: list) -> set[tuple[int, str]]:
    """Alle belegten Host-Ports aus bestehenden Servern ermitteln.

    Liefert (Host-Port, Protokoll)-Tupel. Protokoll-bewusst, weil dieselbe
    Port-Nummer auf TCP und UDP parallel belegt sein kann (z. B. Satisfactory
    7777/udp + 7777/tcp).
    """
    used: set[tuple[int, str]] = set()
    for srv in servers:
        if not srv.port_mappings:
            continue
        try:
            mappings = json.loads(srv.port_mappings) if isinstance(srv.port_mappings, str) else srv.port_mappings
            for key, host_port in mappings.items():
                if host_port is None:
                    continue
                # Key-Format "container_port/protocol" — Protokoll aus dem Key lesen.
                proto = key.rsplit("/", 1)[-1] if isinstance(key, str) and "/" in key else "tcp"
                used.add((int(host_port), proto))
        except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
            pass
    return used


def allocate_ports(
    template: dict[str, Any],
    used_ports: set[tuple[int, str]],
) -> dict[str, int | None]:
    """Freie Host-Ports für alle Template-Ports zuweisen.

    Versucht zuerst den Standard-Port, dann den nächsten freien.
    Belegung wird pro (Port, Protokoll) verfolgt, damit dieselbe Port-Nummer
    auf UDP und TCP parallel vergeben werden kann (z. B. Satisfactory 7777).
    Nennt das Template dieselbe Container-Nummer in UDP und TCP, bekommen beide
    dieselbe Host-Nummer.
    Returns: {\"container_port/protocol\": host_port_or_None}
    """
    allocated: dict[str, int | None] = {}
    # 25565/tcp hält auf jedem Node der mc-router. Hostname-geroutete Server
    # (routing tcp) veröffentlichen keinen Host-Port und stören nicht; alle
    # anderen dürfen nie dorthin ausweichen (z. B. der zweite Satisfactory-
    # Server je Node: 7777/tcp belegt -> nächster freier wäre 25565).
    if template.get("routing") != "tcp":
        used_ports = used_ports | {(AUTO_PORT_MIN, "tcp")}
    ports = template.get("ports", [])
    for port_def in ports:
        container_port = port_def["container"]
        protocol = port_def["protocol"]
        key = f"{container_port}/{protocol}"

        # Dieselbe Container-Nummer in UDP und TCP (Satisfactory 7777: ein
        # `-Port=` für beide): Das Spiel kennt nur eine Nummer, also eine
        # Host-Nummer, die in beiden Protokollen frei ist. Der zweite Eintrag
        # übernimmt sie vom ersten. Gilt nur, wenn beide hier zusammen vergeben
        # werden — sync_allocated_ports lässt bestehende Zuweisungen stehen.
        other = "tcp" if protocol == "udp" else "udp"
        paired = any(p["container"] == container_port and p["protocol"] == other for p in ports)
        if paired and f"{container_port}/{other}" in allocated:
            allocated[key] = allocated[f"{container_port}/{other}"]
            continue

        # Host-Ports nur aus dem festen Bereich: Ein Template konnte vorher über
        # seinen Container-Port jeden freien Host-Port belegen (z. B. 3306 oder
        # 8000 öffentlich) — Docker veröffentlicht an der Firewall vorbei.
        # Außerhalb liegende Container-Ports (Factorio 34197, SE 27016) bekommen
        # den nächsten freien Port aus dem Bereich; `match_host_env` reicht ihn
        # dem Spiel durch. Bestehende Zuweisungen bleiben (sync_allocated_ports).
        candidate = container_port if AUTO_PORT_MIN <= container_port <= AUTO_PORT_MAX else AUTO_PORT_MIN

        while candidate <= AUTO_PORT_MAX:
            if (candidate, protocol) not in used_ports and not (paired and (candidate, other) in used_ports):
                allocated[key] = candidate
                used_ports.add((candidate, protocol))  # Für nächste Iteration merken
                if paired:
                    used_ports.add((candidate, other))
                break
            candidate += 1
        else:
            # Kein freier Port gefunden — None setzen
            allocated[key] = None

    return allocated


def sync_allocated_ports(
    template: dict[str, Any],
    previous: dict[str, int | None] | None,
    used_ports: set[tuple[int, str]],
) -> dict[str, int | None]:
    """Bestehende Host-Port-Zuweisungen mit dem aktuellen Template-Layout abgleichen.

    Für Recreate: Ports, die das Template weiterhin definiert, behalten ihre
    bisherige Host-Zuweisung; neu hinzugekommene Template-Ports werden frisch
    allokiert; im Template entfallene Ports werden verworfen. Damit übernehmen
    bestehende Server Template-Port-Änderungen (z. B. Satisfactory 1.0:
    7777/tcp neu, 15000/15777 entfallen), ohne funktionierende Zuweisungen
    zu verlieren.
    Returns: {"container_port/protocol": host_port_or_None}
    """
    previous = previous or {}
    synced: dict[str, int | None] = {}
    new_defs: list[dict[str, Any]] = []
    for port_def in template.get("ports") or []:
        key = f"{port_def['container']}/{port_def['protocol']}"
        # None bedeutet: die frühere Allokation ist fehlgeschlagen. Solche
        # Ports werden neu allokiert, sonst bliebe der Server dauerhaft ohne
        # Host-Mapping — auch über beliebig viele Recreates hinweg.
        if key in previous and previous[key] is not None:
            synced[key] = previous[key]
        else:
            new_defs.append(port_def)
    if new_defs:
        synced.update(allocate_ports({"ports": new_defs, "routing": template.get("routing")}, used_ports))
    return synced


# Sicherheitsprofil: Capability-Basissatz und security_opt liegen in
# services/docker.py (unterste Schicht) — der Runner nutzt dieselben.
_PRIVILEGED_PORT_MAX = 1023


def container_security(template: dict[str, Any]) -> dict[str, Any]:
    """Capability- und Security-Profil für einen Game-Container.

    Bewusst **nicht** aus dem Template konfigurierbar: sonst könnte sich
    ein Org-Template selbst Capabilities zuteilen, was den Zweck der
    Härtung aufhebt. Einzige Ableitung aus dem Template ist
    NET_BIND_SERVICE für Ports unter 1024.
    """
    caps = list(BASE_CAPABILITIES)

    needs_bind = False
    for port_def in template.get("ports", []) or []:
        try:
            if int(port_def.get("container", 0)) <= _PRIVILEGED_PORT_MAX:
                needs_bind = True
                break
        except (TypeError, ValueError):
            continue
    try:
        default_port = int(template.get("default_port") or 0)
    except (TypeError, ValueError):
        default_port = 0
    if 0 < default_port <= _PRIVILEGED_PORT_MAX:
        needs_bind = True

    if needs_bind:
        caps.append("NET_BIND_SERVICE")

    return {
        "cap_drop": ["ALL"],
        "cap_add": caps,
        # Verhindert, dass ein Prozess im Container über setuid-Binaries
        # mehr Rechte bekommt als der Elternprozess hatte.
        "security_opt": list(DEFAULT_SECURITY_OPT),
    }


def build_container_config(
    template: dict[str, Any],
    server_name: str,
    domain: str | None,
    game_config: dict[str, str] | None,
    cpu_limit: int,
    ram_limit_mb: int,
    allocated_ports: dict[str, int | None] | None = None,
    existing_volumes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Komplette Container-Konfiguration aus Template + Benutzerkonfiguration bauen.

    Args:
        allocated_ports: Vorab zugewiesene Host-Ports {\"port/proto\": host_port}.
                         Wenn None, werden Standard-Ports verwendet.
        existing_volumes: Beim Recreate: {container_pfad: volume_name} des alten
                          Containers. Für identische Mount-Pfade wird der alte
                          Volume-Name wiederverwendet, damit Saves erhalten
                          bleiben, auch wenn sich das Namensschema geändert hat
                          (Altbestand: "<container>-data" statt Pfad-Slug).
    """
    # Umgebungsvariablen zusammenführen
    env = dict(template.get("environment", {}))
    if game_config:
        env.update(game_config)

    # CurseForge-Modpack: der API-Key des Betreibers kommt aus der
    # Backend-Umgebung direkt in die Container-ENV — er wird bewusst **nicht**
    # in `servers.game_config` gespeichert, weil die Spalte über
    # `ServerResponse` an jeden mit `server.view` ausgeliefert und im
    # Aktivitätsprotokoll im Klartext festgehalten wird.
    # Das itzg-Image lädt das Pack bei `TYPE=AUTO_CURSEFORGE` selbst herunter
    # und braucht den Key dafür; für jeden anderen Typ und jedes andere
    # Template ändert sich hier nichts.
    if str(env.get("TYPE") or "").strip().upper() == "AUTO_CURSEFORGE":
        cf_api_key = os.environ.get("CURSEFORGE_API_KEY", "").strip()
        if cf_api_key:
            env["CF_API_KEY"] = cf_api_key

    # Ports — Routing bestimmt ob Host-Ports nötig sind
    routing = template.get("routing", "tcp")
    port_mappings: dict[str, int | None] = {}

    if routing == "tcp" and domain is not None:
        # mc-router übernimmt das Routing — keine Host-Ports nötig
        for port_def in template.get("ports", []):
            key = f"{port_def['container']}/{port_def['protocol']}"
            port_mappings[key] = None  # type: ignore[assignment]
    elif domain is not None and routing == "http":
        # Traefik HTTP-Routing — keine Host-Ports
        for port_def in template.get("ports", []):
            key = f"{port_def['container']}/{port_def['protocol']}"
            port_mappings[key] = None  # type: ignore[assignment]
    elif allocated_ports:
        # Ohne Domain oder UDP: Host-Port-Mapping mit automatischer Zuweisung
        port_mappings = allocated_ports
    else:
        for port_def in template.get("ports", []):
            key = f"{port_def['container']}/{port_def['protocol']}"
            port_mappings[key] = port_def["container"]

    # Host-Bind-Interface pro Port. Ohne Angabe bindet Docker auf 0.0.0.0 —
    # für Verwaltungsports (RCON) ist das zu offen: das Panel spricht RCON
    # über das interne Docker-Netz an (Container-Name), ein öffentlich
    # erreichbarer Host-Port ist dafür nicht nötig. Templates setzen deshalb
    # `bind: 127.0.0.1` auf solchen Ports.
    port_binds: dict[str, str] = {}
    for port_def in template.get("ports", []) or []:
        bind = port_def.get("bind")
        if bind:
            port_binds[f"{port_def['container']}/{port_def['protocol']}"] = bind

    # Traefik-Labels
    # match_host_env: Container-Port folgt dem Host-Port (siehe TemplatePortIn).
    # Auf Kopien arbeiten — allocated_ports ist die in der DB gespeicherte
    # Zuweisung und bleibt nach Template-Port verschlüsselt.
    port_mappings = dict(port_mappings)
    for port_def in template.get("ports", []) or []:
        env_name = port_def.get("match_host_env")
        key = f"{port_def['container']}/{port_def['protocol']}"
        host_port = port_mappings.get(key)
        if not env_name or host_port is None:
            continue
        env[env_name] = str(host_port)
        if host_port != port_def["container"]:
            new_key = f"{host_port}/{port_def['protocol']}"
            port_mappings[new_key] = port_mappings.pop(key)
            if key in port_binds:
                port_binds[new_key] = port_binds.pop(key)

    routing = template.get("routing", "tcp")
    default_port = template.get("default_port", 25565)
    labels = generate_labels(server_name, domain, default_port, routing)

    # Volumes — pro Eintrag eigener Docker-named-Volume.
    # Vorher (Bug): alle Eintraege mappten auf "nexus-{name}-data" → mehrere
    # Volumes ueberschrieben sich gegenseitig. Jetzt: stabiler Suffix aus dem
    # Container-Pfad, sodass Recreate denselben Volume wiederverwendet und
    # Daten erhalten bleiben.
    volumes: dict[str, dict[str, str]] = {}
    safe_name = safe_resource_name(server_name)
    used_names: set[str] = set()
    for vol in template.get("volumes", []):
        # Recreate: Volume des alten Containers am selben Pfad wiederverwenden
        if existing_volumes and vol["container"] in existing_volumes:
            reused = existing_volumes[vol["container"]]
            if reused not in used_names:
                used_names.add(reused)
                volumes[reused] = {"bind": vol["container"], "mode": "rw"}
                continue
        slug = "".join(ch if ch.isalnum() else "-" for ch in vol["container"]).strip("-").lower()
        slug = slug or "data"
        host_path = f"nexus-{safe_name}-{slug}"
        # Falls ein anderes Volume zufaellig denselben Slug erzeugt, einen Index anhaengen.
        idx = 2
        while host_path in used_names:
            host_path = f"nexus-{safe_name}-{slug}-{idx}"
            idx += 1
        used_names.add(host_path)
        volumes[host_path] = {"bind": vol["container"], "mode": "rw"}

    # command_template: eigenes Startscript, ersetzt das Image-Entrypoint
    # (sh -c). Sonderfall python_runner: dessen command_template enthält
    # {ENTRYPOINT}-Platzhalter und wird vom Runner-Builder (services/runner.py)
    # aufgelöst — hier bewusst ignorieren, wie überall sonst im Code.
    entrypoint = None
    command = None
    start_script = template.get("command_template")
    if start_script and template.get("slug") != "python_runner":
        entrypoint = ["/bin/sh", "-c"]
        command = [start_script]

    # RCON-Protokoll 'stdin' schreibt Befehle in die Standardeingabe des
    # laufenden Spielprozesses — dafür muss der Container mit offener
    # stdin erzeugt werden. Nur dieses Protokoll bekommt sie; alle
    # anderen Templates bleiben unverändert (kein stdin_open).
    rcon_cfg = template.get("rcon") or {}
    needs_stdin = str(rcon_cfg.get("protocol") or "").strip().lower() == "stdin"

    # Sicherheitsprofil (siehe _container_security)
    security = container_security(template)

    return {
        "image": template["image"],
        "name": f"nexus-{safe_name}",
        "entrypoint": entrypoint,
        "command": command,
        "environment": env,
        "ports": port_mappings,
        "port_binds": port_binds,
        "labels": labels,
        "volumes": volumes,
        "stdin_open": needs_stdin,
        "cap_drop": security["cap_drop"],
        "cap_add": security["cap_add"],
        "security_opt": security["security_opt"],
        "cpu_count": cpu_limit,
        "mem_limit": f"{ram_limit_mb}m",
        "restart_policy": {"Name": "unless-stopped"},
        "detach": True,
        "network": settings.traefik_network if (domain or routing == "tcp") else None,
    }
