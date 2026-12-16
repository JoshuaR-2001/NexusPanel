"""Tastet Ressourcen und Spielerlisten ab.

Ressourcen: alle laufenden Server im Takt, auch ohne Zuschauer — sonst hätte
der Monitoring-Tab beim Öffnen keinen Verlauf (`stats_history`: 30 Minuten).
Spielerlisten: nur, solange jemand zusieht. Der Server fragt einmal ab und
verteilt an alle Zuschauer: fünf offene Tabs erzeugen eine Abfrage statt fünf.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

from sqlalchemy import select

from app.models.base import get_async_session_factory
from app.models.server import Server
from app.services import events
from app.services.event_topics import parse_topic, topic_server

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_SECONDS = 5
HISTORY_SECONDS = 30 * 60
# Docker wartet bei einem Node ohne Tunnel bis zu 30 s — so lange darf eine
# Messung den Takt der anderen Server nicht aufhalten.
STATS_TIMEOUT_SECONDS = 5
# Bis zu diesem Alter gilt die jüngste Messung als aktuell (ein Takt dauert gut 5 s).
LATEST_MAX_AGE_SECONDS = 15

# shortcut: Verlauf nur im Speicher dieses Prozesses — nach einem Backend-Neustart
# beginnt er leer. In die Datenbank damit, sobald das stört oder es mehrere Worker gibt.
_history: dict[int, deque[dict]] = {}
_latest: dict[int, dict] = {}
# Rohzähler der vorigen Messung je Server: (Container-ID, CPU-Zeit Container, CPU-Zeit Host).
# Ungültig bei neuer Container-ID (neu erstellt) oder kleinerem Zähler (neu gestartet).
_cpu_counters: dict[int, tuple[str, int, int]] = {}


def latest_stats(server_id: int) -> dict | None:
    """Jüngste Messung mit allen Feldern — oder None, wenn sie fehlt oder zu alt ist."""
    stats = _latest.get(server_id)
    if stats is not None and stats["t"] >= (time.time() - LATEST_MAX_AGE_SECONDS) * 1000:
        return stats
    return None


def stats_history(server_id: int) -> list[dict]:
    """Messpunkte der letzten 30 Minuten, älteste zuerst (`t` in Millisekunden)."""
    cutoff = (time.time() - HISTORY_SECONDS) * 1000
    return [point for point in _history.get(server_id, ()) if point["t"] >= cutoff]


async def running_servers() -> list[Server]:
    """Server, deren Container läuft — mit allen Spalten, die der Takt braucht.

    Eine Abfrage je Takt statt einer Sitzung je Server: die Zeilen stammen aus
    demselben Takt, älter als die bisherige Einzelabfrage sind sie nur um Millisekunden.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(Server).where(Server.status.in_(("running", "starting")), Server.container_id.is_not(None))
        )
        return list(result.scalars())


def watched_server_ids() -> set[int]:
    """Server-IDs, für die gerade mindestens ein Abo besteht."""
    watched: set[int] = set()
    for topic in events.active_topics():
        parsed = parse_topic(topic)
        if parsed is not None and parsed[0] == "server":
            watched.add(parsed[1])
    return watched


async def sample_server(server: Server, *, with_players: bool = True) -> None:
    """Einen Server abtasten, den Messpunkt merken und die Ergebnisse publizieren.

    Nutzt dieselben Funktionen wie die REST-Endpunkte, damit sich Zahlen im
    Panel nicht je nach Weg unterscheiden. Stats und Spielerliste sind
    voneinander unabhängig: viele Templates haben gar keine Spielerliste, das
    darf die Ressourcenanzeige nicht mitreißen.

    `server` kommt aus `running_servers()` dieses Takts; die Messung selbst
    braucht keine Datenbank, nur die Spielerliste (Vorlage) öffnet eine Sitzung.
    """
    from app.services.docker import docker_url, get_container_stats_once
    from app.services.players_service import fetch_players

    if not server.container_id or server.status not in ("running", "starting"):
        return

    server_id = server.id
    container_id = server.container_id
    vorher = _cpu_counters.pop(server_id, None)
    try:
        # Docker-Aufruf blockiert (entfernter Node bis zum Timeout) — nicht im Event-Loop.
        stats, zaehler = await asyncio.wait_for(
            asyncio.to_thread(
                get_container_stats_once, container_id, base_url=docker_url(server.node_id),
                cpu_limit=server.cpu_limit,
                previous=vorher[1:] if vorher and vorher[0] == container_id else None,
            ),
            timeout=STATS_TIMEOUT_SECONDS,
        )
        if zaehler is not None:
            _cpu_counters[server_id] = (container_id, *zaehler)
    except Exception:
        logger.debug("Stats für Server %s nicht abrufbar", server_id)
        stats = None

    # Eine gescheiterte Messung liefert lauter Nullen (`status: error`) — im
    # Verlauf sähe das wie ein Absturz aus. Die erste Messung eines Containers
    # hat noch keinen CPU-Wert (None): ebenfalls kein Punkt, erst im nächsten Takt.
    if stats and stats.get("status") != "error":
        # Der Zeitstempel geht mit ins Ereignis: der Browser erkennt daran
        # Punkte, die er schon aus dem Verlauf hat.
        stats["t"] = int(time.time() * 1000)
        _latest[server_id] = stats
        _history.setdefault(server_id, deque(maxlen=HISTORY_SECONDS // SAMPLE_INTERVAL_SECONDS)).append(
            {"t": stats["t"], "cpu_percent": stats["cpu_percent"], "memory_usage_mb": stats["memory_usage_mb"]}
        )
        events.publish(topic_server(server_id), "server.stats", stats)

    if not with_players:
        return

    try:
        # Sitzung erst hier: die Messung oben kann auf einem entfernten Node hängen
        # und hielte sonst eine Pool-Verbindung fest.
        async with get_async_session_factory()() as db:
            players = await fetch_players(db, server)
    except Exception:
        # RCON tot, Template ohne Spielerliste, Parserfehler — alles kein
        # Grund, den Takt zu stören.
        logger.debug("Spielerliste für Server %s nicht abrufbar", server_id)
        return

    events.publish(
        topic_server(server_id),
        "server.players",
        {"players": players, "count": len(players)},
    )


async def run_live_sampler(stop: asyncio.Event) -> None:
    """Dauerläufer: tastet im Takt alle laufenden Server ab."""
    logger.info("Live-Sampler gestartet")
    while not stop.is_set():
        try:
            watched = watched_server_ids()
            servers = await running_servers()
            server_ids = {s.id for s in servers}
            # Gestoppte oder gelöschte Server: Verlauf weg, sobald er leer gealtert ist.
            for sid in set(_history) - server_ids:
                if not stats_history(sid):
                    del _history[sid]
                    _latest.pop(sid, None)
            for sid in set(_cpu_counters) - server_ids:
                del _cpu_counters[sid]
            if servers:
                await asyncio.gather(
                    *(sample_server(s, with_players=s.id in watched) for s in servers),
                    return_exceptions=True,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Sampler-Durchlauf fehlgeschlagen")

        try:
            await asyncio.wait_for(stop.wait(), timeout=SAMPLE_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
    logger.info("Live-Sampler beendet")
