"""Auflösung der RCON-Einstellungen eines Servers.

Diese Logik stand bis 2026-07-25 dreimal fast identisch im Code
(``api/players.py`` zweimal, ``api/websocket.py`` einmal) — jede Kopie
mit eigenen Defaults. Da die drei Stellen entscheiden, ob Console und
Spielerliste funktionieren, liegt sie jetzt an einer Stelle.

Passwort-Rangfolge (unverändert zum Bestand):
``servers.game_config`` → ``template.environment[password_env]`` →
``template.rcon.password``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from app.core.encryption import decrypt_value
from app.services.rcon_adapters import RconTarget, is_configured, normalize_protocol

logger = logging.getLogger(__name__)

DEFAULT_PORT = 25575
DEFAULT_PASSWORD_ENV = "RCON_PASSWORD"


@dataclass
class RconSettings:
    """Aufgelöste RCON-Konfiguration eines konkreten Servers."""

    protocol: str
    port: int
    password: str
    config: dict[str, Any]
    available: bool

    @property
    def list_command(self) -> str:
        return str(self.config.get("list_command") or self.config.get("command") or "list")

    @property
    def list_format(self) -> str | None:
        fmt = self.config.get("list_format")
        return str(fmt) if fmt else None

    @property
    def parse_regex(self) -> str | None:
        rx = self.config.get("parse_regex")
        return str(rx) if rx else None

    def target(
        self,
        *,
        host: str,
        container_id: str,
        base_url: str | None = None,
        proxy: tuple[str, int] | None = None,
    ) -> RconTarget:
        return RconTarget(
            protocol=self.protocol,
            host=host,
            port=self.port,
            password=self.password,
            container_id=container_id,
            config=self.config,
            base_url=base_url,
            proxy=proxy,
        )

    def target_for(self, server: Any) -> RconTarget:
        """Ziel für einen Server — lokal über den Container-Namen, auf
        entfernten Nodes über Container-IP + SOCKS5 (blockiert kurz: Docker-Inspect)."""
        from app.services.docker import rcon_endpoint

        host, base_url, proxy = rcon_endpoint(server.container_id, server.node_id)
        return self.target(host=host, container_id=server.container_id, base_url=base_url, proxy=proxy)


def _decrypt(value: str | None) -> str:
    """Passwort entschlüsseln, falls verschlüsselt, sonst unverändert.

    Bestandsdaten liegen im Klartext in ``game_config`` — der Fallback
    ist deshalb kein Notnagel, sondern der Normalfall.
    """
    if not value:
        return ""
    try:
        return decrypt_value(value) or ""
    except Exception:
        return value


def _game_config(server: Any) -> dict[str, Any]:
    raw = getattr(server, "game_config", None)
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def declares_rcon(template: dict[str, Any] | None) -> bool:
    """Hat das Template überhaupt einen Befehlskanal?

    Ja mit ``rcon``-Abschnitt oder (Altbestand) mit dem Passwort in
    ``environment``. Ohne diese Prüfung galt jedes Template als Source-RCON,
    sobald in ``game_config`` ein Passwort stand — und das erzeugte das Panel
    beim Anlegen selbst. Space Engineers, Valheim und Satisfactory meldeten
    deshalb „RCON nicht erreichbar“, statt die Spieler aus dem Log zu lesen.
    """
    template = template or {}
    config = template.get("rcon") or {}
    pw_env = str(config.get("password_env") or DEFAULT_PASSWORD_ENV)
    return bool(config) or bool((template.get("environment") or {}).get(pw_env))


def resolve_rcon(template: dict[str, Any] | None, server: Any) -> RconSettings:
    """RCON-Einstellungen für einen Server ermitteln.

    Liefert immer ein Objekt — ``available=False`` heißt „kein
    Befehlskanal", worauf die Aufrufer mit Log-Parsing bzw. einer
    Hinweismeldung reagieren.
    """
    config: dict[str, Any] = dict((template or {}).get("rcon") or {})
    protocol = normalize_protocol(config)

    try:
        port = int(config.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT

    pw_env = str(config.get("password_env") or DEFAULT_PASSWORD_ENV)
    password = str(config.get("password") or "")
    password = str((template or {}).get("environment", {}).get(pw_env, password) or "")
    game_cfg = _game_config(server)
    if game_cfg:
        password = str(
            game_cfg.get(pw_env) or game_cfg.get(DEFAULT_PASSWORD_ENV) or password or ""
        )
    password = _decrypt(password)

    return RconSettings(
        protocol=protocol,
        port=port,
        password=password,
        config=config,
        available=declares_rcon(template) and is_configured(config, password),
    )
