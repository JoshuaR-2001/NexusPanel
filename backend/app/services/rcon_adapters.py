"""RCON-Adapter: ein Befehlskanal, mehrere Protokolle.

Bis 2026-07-25 war „RCON" im Panel gleichbedeutend mit dem binären
Source-RCON-Protokoll. Das passt für Minecraft, Factorio, Palworld und
ARK — aber viele Server bringen etwas anderes mit oder gar nichts. Das
Template wählt deshalb über ``rcon.protocol``:

``source`` (Default)
    Binäres Source-RCON. Unverändertes Bestandsverhalten.

``http``
    Frei konfigurierbare HTTP-Anfrage — Methode, Pfad, Header, Body und
    optional ein JSON-Pfad für die Antwort. Für Server mit eigener
    Admin-API.

``stdin``
    Für Server ganz ohne Fernsteuerung: der Befehl wird in die
    Standardeingabe des Containers geschrieben, die Antwort aus den
    Logs gelesen. Bewusst **kein** ``docker exec`` — das war K2
    (Shell-RCE) und bleibt geschlossen.

Das Panel spricht alle Protokolle über das interne Docker-Netz an
(Container-Name als Host); ein veröffentlichter Host-Port wird dafür
nicht gebraucht.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from app.services.rcon import RconError, execute_rcon_command

logger = logging.getLogger(__name__)

PROTOCOLS = ("source", "http", "stdin")

# Obergrenzen für die frei konfigurierbaren Protokolle.
_HTTP_TIMEOUT_DEFAULT = 10.0
_HTTP_TIMEOUT_MAX = 30.0
_HTTP_MAX_RESPONSE = 256 * 1024
_STDIN_WAIT_DEFAULT = 1.0
_STDIN_WAIT_MAX = 10.0
_STDIN_TAIL_DEFAULT = 40


@dataclass
class RconTarget:
    """Alles, was ein Adapter braucht, um einen Befehl abzusetzen."""

    protocol: str
    host: str  # Container-Name im Docker-Netz
    port: int
    password: str
    container_id: str
    config: dict[str, Any] = field(default_factory=dict)
    # Multi-Node: Docker-Adresse des Nodes (None = lokal) und SOCKS5-Proxy,
    # über den `host` erreichbar ist (None = direkt, d. h. lokaler Node).
    base_url: str | None = None
    proxy: tuple[str, int] | None = None


def normalize_protocol(config: dict[str, Any] | None) -> str:
    """Protokoll aus dem Template lesen; unbekannte Werte → ``source``."""
    raw = str((config or {}).get("protocol") or "source").strip().lower()
    if raw not in PROTOCOLS:
        logger.warning("Unbekanntes RCON-Protokoll %r — fällt auf 'source' zurück", raw)
        return "source"
    return raw


def is_configured(config: dict[str, Any] | None, password: str | None) -> bool:
    """Kann mit dieser Konfiguration überhaupt ein Befehl gesendet werden?

    Entscheidet, ob Console und Spielerliste im Panel angeboten werden.
    Die Antwort hängt am Protokoll: Source-RCON braucht zwingend ein
    Passwort, eine HTTP-API braucht einen Pfad, ``stdin`` braucht nichts.
    """
    config = config or {}
    protocol = normalize_protocol(config)
    if protocol == "source":
        return bool(password)
    if protocol == "http":
        return bool((config.get("http") or {}).get("path"))
    if protocol == "stdin":
        return True
    return False


def _substitute(template: str, *, command: str, password: str) -> str:
    """Platzhalter in Pfad/Header/Body ersetzen.

    Drei Varianten für den Befehl, weil das Ziel den Kontext bestimmt:

    * ``{command}``      — wörtlich
    * ``{command_json}`` — für JSON-Bodies escaped (ohne Anführungszeichen)
    * ``{command_url}``  — für Query-Strings URL-kodiert

    Wer ``{command}`` in einen JSON-Body setzt, baut sich eine
    Injection-Lücke — deshalb gibt es die anderen beiden.
    """
    return (
        template.replace("{command_json}", json.dumps(command)[1:-1])
        .replace("{command_url}", quote(command, safe=""))
        .replace("{command}", command)
        .replace("{password}", password)
    )


def _extract_json_path(payload: Any, path: str) -> Any:
    """Punkt-Pfad in einer JSON-Antwort auflösen (``result.output``).

    Listen werden über numerische Segmente adressiert (``lines.0``).
    Greift der Pfad nicht, kommt die Rohantwort zurück — eine leere
    Console wäre für den Nutzer schlechter als zu viel Text.
    """
    current = payload
    for part in path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return payload
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return payload
        else:
            return payload
    return current


async def _execute_http(target: RconTarget, command: str) -> str:
    """Befehl über eine HTTP-API des Servers absetzen."""
    if target.proxy is not None:
        # Ausbaustufe 2: HTTP-RCON zu entfernten Nodes (bräuchte einen
        # SOCKS-fähigen HTTP-Client). Lieber klar scheitern als hängen.
        raise RconError("HTTP-Befehlskanal wird auf entfernten Nodes noch nicht unterstützt")
    cfg = target.config.get("http") or {}
    path = str(cfg.get("path") or "")
    if not path:
        raise RconError("HTTP-RCON ist ohne 'path' im Template nicht nutzbar")

    scheme = "https" if str(cfg.get("scheme", "http")).lower() == "https" else "http"
    method = str(cfg.get("method", "POST")).upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise RconError(f"HTTP-Methode '{method}' ist nicht erlaubt")

    try:
        timeout = min(float(cfg.get("timeout", _HTTP_TIMEOUT_DEFAULT)), _HTTP_TIMEOUT_MAX)
    except (TypeError, ValueError):
        timeout = _HTTP_TIMEOUT_DEFAULT

    subst = {"command": command, "password": target.password}
    resolved_path = _substitute(path, **subst)
    # K1 (SSRF): Der Pfad muss ein reiner Pfad bleiben. Ohne führendes '/'
    # könnte er eine Authority einleiten (z.B. "@docker-socket-proxy:2375/…"),
    # womit die Anfrage nicht mehr zum Spielserver, sondern zu einem frei
    # wählbaren internen Host ginge (Docker-Socket-Proxy → Host-Root). Der
    # `{command}`-Platzhalter kann zur Laufzeit beliebigen Text einschleusen,
    # deshalb wird NACH der Substitution geprüft.
    if not resolved_path.startswith("/") or resolved_path.startswith("//"):
        raise RconError("HTTP-RCON: 'path' muss ein absoluter Pfad sein (mit '/')")
    url = f"{scheme}://{target.host}:{target.port}{resolved_path}"
    parsed = httpx.URL(url)
    # Zielhost/-port müssen exakt der eigene Container bleiben. Fängt jede
    # Umlenkung ab, die die String-Konkatenation trotz obiger Prüfung erlaubt.
    # Vergleich gegen die NORMALISIERTE Erwartung: httpx.URL setzt den Port bei
    # Scheme-Defaults (http→80, https→443) auf None — würde man direkt gegen
    # target.port vergleichen, schlüge eine legitime Konfig mit Port 80/443
    # fälschlich fehl. Beide Seiten über httpx.URL normalisieren.
    expected = httpx.URL(f"{scheme}://{target.host}:{target.port}/")
    if parsed.host != expected.host or parsed.port != expected.port or parsed.userinfo:
        raise RconError("HTTP-RCON: Ziel weicht vom Server-Container ab")
    headers = {
        str(k): _substitute(str(v), **subst) for k, v in (cfg.get("headers") or {}).items()
    }
    body = cfg.get("body")
    content = _substitute(str(body), **subst) if body is not None else None

    try:
        # follow_redirects aus: eine Admin-API, die umleitet, ist entweder
        # falsch konfiguriert oder führt uns woandershin — beides wollen
        # wir sehen statt still zu folgen.
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            response = await client.request(method, url, headers=headers, content=content)
    except httpx.HTTPError as exc:
        raise RconError(f"HTTP-Anfrage fehlgeschlagen: {exc}") from exc

    text = response.text[:_HTTP_MAX_RESPONSE]
    if response.status_code >= 400:
        raise RconError(f"HTTP {response.status_code}: {text[:300]}")

    response_path = cfg.get("response_path")
    if response_path:
        try:
            extracted = _extract_json_path(response.json(), str(response_path))
        except (json.JSONDecodeError, ValueError):
            return text
        if isinstance(extracted, (dict, list)):
            return json.dumps(extracted, ensure_ascii=False, indent=2)
        return str(extracted)
    return text


async def _execute_stdin(target: RconTarget, command: str) -> str:
    """Befehl in die Standardeingabe des Containers schreiben.

    Der Container muss mit ``stdin_open`` erzeugt worden sein, sonst gibt
    es keine offene Eingabe. Die Antwort wird — sofern konfiguriert —
    nach kurzer Wartezeit aus den neu hinzugekommenen Logzeilen gelesen.
    """
    from app.services.docker import get_container_logs, write_container_stdin

    cfg = target.config.get("stdin") or {}
    try:
        wait = min(float(cfg.get("wait_seconds", _STDIN_WAIT_DEFAULT)), _STDIN_WAIT_MAX)
    except (TypeError, ValueError):
        wait = _STDIN_WAIT_DEFAULT
    try:
        tail = max(1, min(int(cfg.get("tail", _STDIN_TAIL_DEFAULT)), 500))
    except (TypeError, ValueError):
        tail = _STDIN_TAIL_DEFAULT
    read_logs = bool(cfg.get("read_logs", True))

    before = ""
    if read_logs:
        before = await asyncio.to_thread(get_container_logs, target.container_id, tail, base_url=target.base_url)

    try:
        await asyncio.to_thread(write_container_stdin, target.container_id, command, base_url=target.base_url)
    except Exception as exc:  # docker-py wirft diverse Typen
        raise RconError(f"Eingabe an den Container fehlgeschlagen: {exc}") from exc

    if not read_logs:
        return "[NexusPanel] Befehl gesendet (dieses Template liest keine Antwort aus dem Log)."

    await asyncio.sleep(wait)
    after = await asyncio.to_thread(get_container_logs, target.container_id, tail + 100, base_url=target.base_url)

    # Nur die Zeilen zurückgeben, die seit dem Absenden dazugekommen sind.
    if before and after.startswith(before[: len(before) // 2]):
        new = after[len(before) :] if after.startswith(before) else _tail_diff(before, after)
    else:
        new = _tail_diff(before, after)
    return new.strip() or "[NexusPanel] Keine Antwort im Log."


def _tail_diff(before: str, after: str) -> str:
    """Neue Logzeilen ermitteln, auch wenn das Log-Fenster gewandert ist."""
    if not before:
        return after
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    anchor = before_lines[-1] if before_lines else ""
    for idx in range(len(after_lines) - 1, -1, -1):
        if after_lines[idx] == anchor:
            return "\n".join(after_lines[idx + 1 :])
    return "\n".join(after_lines)


async def execute(target: RconTarget, command: str) -> str:
    """Befehl über das im Template gewählte Protokoll absetzen."""
    if target.protocol == "http":
        return await _execute_http(target, command)
    if target.protocol == "stdin":
        return await _execute_stdin(target, command)
    return await execute_rcon_command(
        host=target.host,
        port=target.port,
        password=target.password,
        command=command,
        proxy=target.proxy,
    )


def parse_response(response: str, parse_regex: str | None) -> list[str] | None:
    """Spielernamen aus einer Antwort ziehen (protokollunabhängig).

    Ergänzt ``services/log_parser.parse_rcon_player_list`` um den Fall,
    dass eine HTTP-API bereits eine saubere Liste liefert: greift das
    Muster mit benannter Gruppe ``name``, werden alle Treffer genommen.
    Ohne Muster liefert die Funktion ``None`` — dann entscheidet der
    Aufrufer.
    """
    if not parse_regex:
        return None
    # Dieselbe ReDoS-Prüfung wie im Log-Parser — das Muster stammt aus dem Template.
    from app.services.log_parser import safe_compile

    pattern = safe_compile(parse_regex)
    if pattern is None:
        return None
    names = [
        (m.groupdict().get("name") or (m.group(1) if m.groups() else m.group(0))).strip()
        for m in pattern.finditer(response)
    ]
    return [n for n in names if n]
