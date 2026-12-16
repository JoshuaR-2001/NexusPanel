"""Docker-Event-Stream → Serverstatus in der Datenbank und auf dem Event-Bus.

Erfasst auch, was nicht vom Panel ausgelöst wurde: Absturz, OOM-Kill,
`docker stop` von Hand. Ohne diesen Listener zeigt ein abgestürzter Server
weiterhin „läuft", bis jemand die Seite neu lädt.

`client.events()` ist **blockierend** und läuft deshalb in einem Worker-Thread,
der die Ereignisse über eine Queue in den Event-Loop reicht — im Event-Loop
selbst würde er alles andere anhalten.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.base import get_async_session_factory
from app.models.server import Server
from app.services import events, expected_stops
from app.services.docker import docker_url, get_docker_client, get_panel_status
from app.services.event_topics import topic_org, topic_server
from app.services.server_notifications import notify_org_members

logger = logging.getLogger(__name__)

# Docker-Aktion → Serverstatus. Alles, was hier nicht steht (exec_create, …),
# wird verworfen. `kill` fehlt bewusst: Es kommt beim Stopp sofort, während der
# Server noch speichert — beendet ist er erst mit `die`.
_ACTION_STATUS = {
    "start": "running",
    "die": "stopped",
    "stop": "stopped",
    "destroy": "deleted",
    # Healthcheck entschieden: die Startphase ist vorbei (auch „unhealthy“ läuft,
    # sonst bliebe der Server für immer auf „startet“).
    "health_status: healthy": "health",
    "health_status: unhealthy": "health",
}

# Server, an denen gerade der Aktions-Endpunkt arbeitet (nur dieser Prozess, ein
# Worker). Deren Status setzt allein der Endpunkt; Wächter und Abgleich halten
# sich raus. Nach einem Backend-Neustart ist die Menge leer — ein liegen-
# gebliebener Zwischenzustand wird dann vom Abgleich (≤ 30 s) korrigiert.
actions_in_flight: set[int] = set()

_BACKOFF_START = 1.0
_BACKOFF_MAX = 30.0
_QUEUE_TIMEOUT = 5.0


def map_action_to_status(action: str) -> str | None:
    """Docker-Aktion auf einen Serverstatus abbilden. Unbekannt → `None`."""
    return _ACTION_STATUS.get(action)


def _exit_code(event: dict) -> int | None:
    """Exit-Code aus dem Ereignis lesen. Fehlt oder unlesbar → `None`."""
    raw = (event.get("Actor") or {}).get("Attributes", {}).get("exitCode")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def container_id_of(event: dict) -> str:
    """Container-ID des Ereignisses. Ab Docker 29 (API 1.56) fehlt `id`, nur `Actor.ID` bleibt."""
    return event.get("id") or (event.get("Actor") or {}).get("ID") or ""


def is_crash(event: dict) -> bool:
    """Ob dieses Ereignis ein unerwartetes Serverende ist.

    Drei Bedingungen, alle nötig:

    * Aktion `die` — nur sie meldet das tatsächliche Prozessende. `stop` und
      `kill` sind die Kommando-Ereignisse und kämen doppelt.
    * Exit-Code ungleich 0. Ein `python_runner` läuft einmal durch und endet
      regulär mit 0 — das ist Erfolg, kein Absturz. Abgestürzte Gameserver und
      OOM-Kills (137) liegen immer darüber.
    * Keine Panel-Markierung. Ein über das Panel gestoppter Container endet mit
      143 und wäre nach den ersten beiden Punkten sonst ein „Absturz".
    """
    if event.get("Action") != "die":
        return False
    code = _exit_code(event)
    if code is None or code == 0:
        return False
    return not expected_stops.was_expected(container_id_of(event))


async def _notify_crash(db, server: Server, exit_code: int | None) -> None:
    """Alle Mitglieder der Org über den Absturz benachrichtigen.

    Bewusst die ganze Org und nicht nur der Eigentümer: wer einen Server
    betreuen darf, soll erfahren, dass er unten ist. Wen es nicht interessiert,
    schaltet die Kategorie „Server" im Profil ab.
    """
    code_hint = f" (Exit-Code {exit_code})" if exit_code is not None else ""
    await notify_org_members(
        db,
        server,
        type="server_crash",
        title="Server unerwartet beendet",
        message=(
            f"„{server.name}“ läuft nicht mehr{code_hint}. "
            "Das Panel hat den Stopp nicht ausgelöst."
        ),
    )
    await db.commit()


async def handle_container_event(event: dict, node_id: int | None = None) -> None:
    """Ein Container-Ereignis verarbeiten: DB schreiben, dann publizieren.

    `node_id` ist der Node, dessen Ereignisstrom das Ereignis geliefert hat
    (None = lokaler Docker). Ein Server, der laut DB auf einem ANDEREN Node
    liegt, wird nicht angefasst — relevant beim Umzug, wenn auf dem alten
    Node noch der Quell-Container abgeräumt wird.
    """
    status = map_action_to_status(event.get("Action", ""))
    if status is None:
        return

    container_id = container_id_of(event)
    if not container_id:
        return

    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(Server).where(Server.container_id == container_id)
        )
        server = result.scalar_one_or_none()
        if server is None:
            # Fremder Container auf demselben Host — nicht unsere Sache.
            return
        if node_id is not None and server.node_id is not None and server.node_id != node_id:
            return
        if server.status == "migrating" or server.id in actions_in_flight:
            # Während eines Umzugs oder einer Panel-Aktion stoppt/startet das Panel
            # Container selbst; den Status setzt dann `services/migration` bzw. der Endpunkt.
            return

        if status == "deleted":
            # Der Container ist weg; der Server-Eintrag bleibt bestehen und gilt
            # als gestoppt. Das Löschen ist Sache des Panel-Endpunkts.
            status = "stopped"
        elif status == "health":
            if server.status != "starting":
                return  # spätes Ereignis — ein gestoppter Server wird davon nicht wieder „läuft“
            status = "running"
        elif status == "running":
            # Mit Healthcheck ist der Server erst beitretbar, wenn der Check grün ist.
            try:
                status = await asyncio.to_thread(
                    get_panel_status, container_id, base_url=docker_url(server.node_id)
                ) or "running"
            except Exception:
                status = "running"

        server_id = server.id
        org_id = server.org_id
        if server.status != status:
            server.status = status
            await db.commit()

        # Absturzmeldung erst nach dem Statusschreiben: wer die Meldung aufs
        # Handy bekommt und sofort ins Panel schaut, soll dort „gestoppt"
        # vorfinden und nicht noch „läuft".
        if is_crash(event) and expected_stops.should_warn_crash(server_id):
            try:
                await _notify_crash(db, server, _exit_code(event))
            except Exception:
                # Eine fehlgeschlagene Benachrichtigung darf die
                # Statusverfolgung nicht anhalten — sie ist das Wichtigere.
                logger.exception(
                    "Absturzmeldung für Server %s fehlgeschlagen", server_id
                )
                await db.rollback()

    payload = {
        "server_id": server_id,
        "status": status,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    events.publish(topic_server(server_id), "server.status", payload)
    events.publish(topic_org(org_id), "server.status", payload)


def _blocking_stream(
    queue: asyncio.Queue,
    loop: asyncio.AbstractEventLoop,
    stop: asyncio.Event,
    since: int | None,
    base_url: str | None = None,
) -> None:
    """Läuft im Worker-Thread und schiebt Ereignisse in die Queue."""
    client = get_docker_client(base_url)
    try:
        for event in client.events(
            decode=True, filters={"type": "container"}, since=since
        ):
            if stop.is_set():
                return
            loop.call_soon_threadsafe(queue.put_nowait, event)
    finally:
        try:
            client.close()
        except Exception:  # pragma: no cover — Close-Fehler nie weiterreichen
            pass


async def run_docker_event_listener(
    stop: asyncio.Event, node_id: int | None = None, base_url: str | None = None
) -> None:
    """Dauerläufer mit Backoff für EINEN Node. Endet, wenn `stop` gesetzt wird.

    Ohne Argumente: lokaler Docker (Verhalten vor Multi-Node). Für entfernte
    Nodes startet `services/node_monitor` je Node einen eigenen Läufer.
    """
    backoff = _BACKOFF_START
    since: int | None = None
    loop = asyncio.get_running_loop()

    logger.info("Docker-Event-Listener gestartet (Node %s)", node_id if node_id is not None else "lokal")

    while not stop.is_set():
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=1000)
        worker = asyncio.create_task(
            asyncio.to_thread(_blocking_stream, queue, loop, stop, since, base_url)
        )
        try:
            while not stop.is_set():
                try:
                    event = await asyncio.wait_for(
                        queue.get(), timeout=_QUEUE_TIMEOUT
                    )
                except asyncio.TimeoutError:
                    # Nichts passiert — der Normalfall. Nur prüfen, ob der
                    # Stream noch lebt.
                    if worker.done():
                        break
                    continue

                since = event.get("time", since)
                backoff = _BACKOFF_START
                try:
                    await handle_container_event(event, node_id)
                except Exception:
                    logger.exception(
                        "Docker-Ereignis konnte nicht verarbeitet werden: %s",
                        event.get("Action"),
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Docker-Event-Listener abgebrochen")
        finally:
            worker.cancel()

        if stop.is_set():
            break

        logger.warning(
            "Docker-Event-Stream beendet, neuer Versuch in %.0f s", backoff
        )
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, _BACKOFF_MAX)

    logger.info("Docker-Event-Listener beendet")
