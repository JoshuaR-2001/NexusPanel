"""Spielerliste eines Servers ermitteln — ohne Rechteprüfung.

Herausgelöst aus `api/players.py`, damit der Live-Sampler denselben Weg nutzt
wie der REST-Endpunkt. Sonst unterschieden sich die Zahlen im Panel je nachdem,
über welchen Weg sie kamen.

**Diese Funktion prüft keine Rechte.** Aufrufer aus dem HTTP-Kontext müssen das
vorher tun (`server.view`); der Sampler ruft sie nur für Server auf, für die
bereits ein autorisiertes Abo besteht.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.org_template import OrgTemplate
from app.models.server import Server
from app.services.docker import docker_url, get_container_logs, get_docker_client
from app.services.log_parser import parse_palworld_player_list, parse_rcon_player_list
from app.services.rcon import RconError
from app.services.rcon_adapters import execute as execute_command
from app.services.rcon_config import resolve_rcon
from app.services.templates import get_effective_template

logger = logging.getLogger(__name__)


# Vorlage je (Slug, Org) für die Spielerliste — der Sampler fragt sie je beobachtetem Server
# alle 5 s. Ungültig nach VORLAGE_TTL_SECONDS oder sobald eine Sitzung eine OrgTemplate
# anlegt, ändert oder löscht und committet (Listener unten); YAML-Vorlagen sind ohnehin gecacht.
VORLAGE_TTL_SECONDS = 60
_vorlagen: dict[tuple[str | None, int | None], tuple[float, dict[str, Any] | None]] = {}


@event.listens_for(Session, "after_flush")
def _vorlage_geschrieben(session: Session, _ctx: Any) -> None:
    if any(isinstance(o, OrgTemplate) for o in (*session.new, *session.dirty, *session.deleted)):
        session.info["vorlage_geaendert"] = True


@event.listens_for(Session, "after_commit")
def _vorlagen_vergessen(session: Session) -> None:
    if session.info.pop("vorlage_geaendert", False):
        _vorlagen.clear()


async def _vorlage(db: AsyncSession, slug: str | None, org_id: int | None) -> dict[str, Any] | None:
    key = (slug, org_id)
    treffer = _vorlagen.get(key)
    if treffer and time.monotonic() - treffer[0] < VORLAGE_TTL_SECONDS:
        return treffer[1]
    template = await get_effective_template(db, slug, org_id)
    _vorlagen[key] = (time.monotonic(), template)
    return template


def get_container_name(container_id: str, *, base_url: str | None = None) -> str:
    """Container-Namen für die RCON-Verbindung ermitteln."""
    client = get_docker_client(base_url)
    try:
        container = client.containers.get(container_id)
        return container.name
    except Exception:
        return container_id[:12]
    finally:
        client.close()


def list_settings(rcon_config: dict, player_list_cfg: dict) -> tuple[str, str]:
    """Befehl und Regex für die Spielerliste: ``rcon``-Abschnitt vor ``player_list`` vor Minecraft-Standard.

    Die Templates pflegen beides unter ``player_list`` — ohne diesen Rückgriff ging an jedes Spiel ``list``.
    """
    command = (
        rcon_config.get("list_command") or rcon_config.get("command")
        or player_list_cfg.get("command") or "list"
    )
    regex = (
        rcon_config.get("parse_regex") or player_list_cfg.get("parse_regex")
        or r"There are (\d+) of a max of (\d+) players online: (.*)"
    )
    return str(command), str(regex)


async def fetch_players(db: AsyncSession, server: Server) -> list[dict]:
    """Spielerliste über den Befehlskanal oder aus den Logs ermitteln.

    Wirft `AppError("RCON_UNREACHABLE")`, wenn der Befehlskanal nicht antwortet
    — eine leere Liste würde „keine Spieler online" vortäuschen, obwohl RCON
    schlicht tot ist.
    """
    if not server.container_id or server.status != "running":
        return []

    # Template laden um RCON-Konfiguration zu ermitteln (DB-first: Org → System → YAML)
    template = await _vorlage(db, server.template_name, server.org_id)
    if template is None:
        return []

    # Auflösung zentral (services/rcon_config) — protokollbewusst:
    # Source-RCON braucht ein Passwort, eine HTTP-API einen Pfad,
    # 'stdin' gar nichts.
    rcon = resolve_rcon(template, server)
    rcon_config = rcon.config

    if not rcon.available:
        # Ohne nutzbaren Befehlskanal versuchen wir Logs zu parsen.
        # Pattern-Quelle: player_list-Konfig des Templates (z. B. Satisfactory
        # "Join succeeded: (.+)"), Legacy-Fallback: rcon.join_pattern.
        try:
            player_list_cfg = template.get("player_list") or {}
            join_pattern = (
                player_list_cfg.get("pattern")
                or rcon_config.get("join_pattern", r"\[Server\].*?(\w+) joined the game")
            )
            # Tail konfigurierbar: Games mit gesprächigen Logs (Satisfactory)
            # brauchen mehr Zeilen, sonst rutschen Joins aus dem Fenster.
            # Cap 10000 == _MAX_LINES des Log-Parsers.
            try:
                tail = min(int(player_list_cfg.get("tail", 500)), 10000)
            except (TypeError, ValueError):
                tail = 500
            # Nur seit dem letzten Start: Sonst bleibt online, wer vor einem
            # Absturz/Neustart beigetreten ist (sein Abgang steht nie im Log).
            logs = await asyncio.to_thread(
                get_container_logs, server.container_id, tail, base_url=docker_url(server.node_id), since_start=True
            )
            leave_pattern = player_list_cfg.get("leave_pattern")
            # Im Thread: das Muster kommt aus dem Template und läuft alle 5 s im
            # Live-Sampler — ein langsames Regex darf den Event-Loop nicht halten.
            if leave_pattern:
                # Mit Leave-Erkennung: Joins und Disconnects chronologisch
                # verrechnen (z. B. Satisfactory via UNetConnection::Close).
                from app.services.log_parser import parse_players_stateful
                parsed = await asyncio.to_thread(parse_players_stateful, logs, join_pattern, leave_pattern)
            else:
                from app.services.log_parser import parse_players_from_logs
                parsed = await asyncio.to_thread(parse_players_from_logs, logs, join_pattern)
            return [{"name": p.name, "identifier": p.identifier} for p in parsed]
        except Exception:
            return []

    # Befehl für die Spielerliste
    list_command, parse_regex = list_settings(rcon_config, template.get("player_list") or {})
    list_format = rcon.list_format

    try:
        # Container-Name als Host verwenden (Docker-internes Netzwerk)
        response = await execute_command(
            await asyncio.to_thread(rcon.target_for, server),
            list_command,
        )
        # Diagnose-Logging: Roh-Antwort und Parse-Resultat (DEBUG, nicht INFO,
        # damit Spielernamen nicht permanent in INFO-Logs landen).
        logger.debug(
            "RCON list response für Server %s (template=%s, protokoll=%s): %r",
            server.id, server.template_name, rcon.protocol, response,
        )
        if list_format == "palworld_csv":
            parsed = parse_palworld_player_list(response)
        else:
            parsed = await asyncio.to_thread(parse_rcon_player_list, response, parse_regex)
        logger.debug(
            "Parsed players für Server %s: %s",
            server.id, [(p.name, p.identifier) for p in parsed],
        )
        return [{"name": p.name, "identifier": p.identifier} for p in parsed]
    except RconError as e:
        # Statt stillschweigend [] zurückzugeben den Fehler ans Frontend
        # melden — sonst sieht der User „Keine Spieler online", obwohl in
        # Wirklichkeit RCON down ist.
        logger.warning("RCON-Fehler für Server %s: %s", server.id, e)
        raise AppError("RCON_UNREACHABLE", f"RCON nicht erreichbar: {e}", 503) from e
