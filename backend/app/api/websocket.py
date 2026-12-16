"""WebSocket-Endpoints für Live-Logs, Console und den zentralen Ereigniskanal."""

import asyncio
import hashlib
import json
import logging
import threading
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import decode_access_token
from app.core.config import settings
from app.core.errors import UnauthorizedError
from app.core.permissions import resolve_permissions
from app.models.base import get_async_session_factory
from app.models.server import Server
from app.models.user import User
from app.services import events
from app.services.docker import docker_url
from app.services.docker import get_container_logs, get_docker_client
from app.services.event_topics import may_subscribe
from app.services.rcon import RconError
from app.services.rcon_adapters import RconTarget
from app.services.rcon_adapters import execute as execute_command
from app.services.rcon_config import resolve_rcon
from app.services.templates import get_effective_template

logger = logging.getLogger(__name__)


# Sentinel für „Stream beendet" — kann nicht mit echten Log-Bytes kollidieren.
_STREAM_END: Any = object()

# Grenzen für /ws/events.
_MAX_TOPICS = 200      # so viele Abos darf eine Verbindung gleichzeitig halten
_RECHECK_SECONDS = 300  # entzogene Rechte wirken spätestens nach dieser Zeit
_PING_SECONDS = 30      # Heartbeat, damit tote Sockets auffallen


async def _safe_send(websocket: WebSocket, text: str) -> bool:
    """Schickt Text an den Client und schluckt Disconnect-Exceptions.

    Returnt False, wenn der Client schon weg ist — Aufrufer kann dann sauber
    abbrechen, ohne dass ein Stack-Trace im Log auftaucht. Wir fangen breit
    `Exception`, weil die zugrundeliegenden websockets/uvicorn-Layer
    unterschiedliche Exception-Typen werfen koennen
    (`WebSocketDisconnect`, `websockets.exceptions.ConnectionClosedError`,
    `RuntimeError("…websocket close…")`).
    """
    try:
        await websocket.send_text(text)
        return True
    except WebSocketDisconnect:
        return False
    except Exception as exc:  # noqa: BLE001
        logger.debug("WebSocket-Send fehlgeschlagen (Client weg?): %s", exc)
        return False


def _start_log_producer(
    log_stream: Any,
    queue: asyncio.Queue,
    loop: asyncio.AbstractEventLoop,
    stop_event: threading.Event,
) -> threading.Thread:
    """Startet genau einen Hintergrund-Thread, der den (blockierenden) Docker-
    Log-Generator iteriert und Chunks thread-sicher in eine asyncio.Queue legt.

    Hintergrund: Der bisherige Ansatz `run_in_executor(next(gen))` mit
    `wait_for(timeout=…)` erzeugt bei jedem Timeout einen Orphan-Thread, der
    weiterhin im blockierenden `next()` festhängt. Mehrere Threads auf dem
    selben Generator sind nicht thread-sicher und Chunks gehen verloren —
    deshalb hier exakt **ein** Producer-Thread + Queue.
    """

    def _pump() -> None:
        try:
            for chunk in log_stream:
                if stop_event.is_set():
                    break
                if chunk is None:
                    continue
                # Thread-sicher in die Queue schieben.
                loop.call_soon_threadsafe(queue.put_nowait, chunk)
        except Exception as exc:  # pragma: no cover - defensiver Pfad
            logger.debug("Log-Producer beendet mit Exception: %s", exc)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, _STREAM_END)

    thread = threading.Thread(target=_pump, name="ws-log-producer", daemon=True)
    thread.start()
    return thread


async def _forward_log_stream(
    websocket: WebSocket,
    log_stream: Any,
    keepalive_interval: float = 15.0,
) -> None:
    """Liest Chunks aus dem Producer-Thread und sendet sie sofort an den Client.

    Sendet alle `keepalive_interval` Sekunden einen leeren String, damit
    Reverse-Proxies (Traefik) die Verbindung nicht wegen Idle-Timeout schließen.
    Der Frontend-Code ignoriert leere Payloads (siehe LogsTab.handleMessage).
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop_event = threading.Event()
    _start_log_producer(log_stream, queue, loop, stop_event)

    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=keepalive_interval)
            except asyncio.TimeoutError:
                # Keepalive senden — wenn Client weg ist, brechen wir ab.
                try:
                    await websocket.send_text("")
                except Exception:
                    break
                continue

            if item is _STREAM_END:
                break

            try:
                if isinstance(item, (bytes, bytearray)):
                    text = bytes(item).decode("utf-8", errors="replace")
                else:
                    text = str(item)
                await websocket.send_text(text)
            except Exception:
                break
    finally:
        stop_event.set()
        # Generator schließen, damit der Producer-Thread aus dem blockierenden
        # next() befreit wird.
        try:
            close_fn = getattr(log_stream, "close", None)
            if callable(close_fn):
                await asyncio.to_thread(close_fn)
        except Exception:
            pass

router = APIRouter(tags=["WebSocket"])


# Präfix für Bearer-Token im Sec-WebSocket-Protocol-Header (K6).
# Der zweite Subprotokoll-Wert `nexus` wird vom Server als Bestätigung
# geechoed, damit der Browser-Handshake erfolgreich ist.
_WS_TOKEN_PROTOCOL_PREFIX = "nexus.token."
_WS_ACK_PROTOCOL = "nexus"


def _extract_ws_token(websocket: WebSocket) -> tuple[str | None, str | None]:
    """Extrahiert den Bearer-Token aus einer WebSocket-Verbindung.

    Rangfolge:
      1. **Sec-WebSocket-Protocol** — bevorzugt seit K6. Der Client sendet
         mehrere Subprotokolle, z. B. `["nexus.token.<jwt>", "nexus"]`. Der
         Server liest den Token aus dem Präfix und muss `nexus` beim
         `accept()` echoen (RFC 6455).
      2. **Cookie** `nx_access` (seit K7) — same-origin Browser-Requests
         schicken den HttpOnly-Cookie automatisch.
      3. **Query-Parameter** `token=` — Legacy-Fallback für ältere Clients,
         Deprecation-Warning wird geloggt.

    Rückgabe: `(token, subprotocol_to_ack)` — `subprotocol_to_ack` ist
    `"nexus"` wenn der Token über Sec-WebSocket-Protocol kam (muss dann
    an `websocket.accept(subprotocol=…)` weitergegeben werden), sonst
    `None`.
    """
    subprotocols_raw = websocket.headers.get("sec-websocket-protocol", "")
    if subprotocols_raw:
        for proto in (p.strip() for p in subprotocols_raw.split(",")):
            if proto.startswith(_WS_TOKEN_PROTOCOL_PREFIX):
                return proto[len(_WS_TOKEN_PROTOCOL_PREFIX):], _WS_ACK_PROTOCOL

    # Das Cookie gilt nur mit Origin-Header (den _check_origin bereits gegen die
    # Panel-Domain geprüft hat). Server-Seiten unter *.BASE_DOMAIN sind same-site
    # zum Panel: der Browser schickt das SameSite=Strict-Cookie auch an eine
    # Angreifer-Subdomain, die /ws/events öffnet — ohne Origin-Bindung läse sie
    # Tickets, Status und container_ids des Opfers mit.
    cookie_token = websocket.cookies.get("nx_access")
    if cookie_token and websocket.headers.get("origin"):
        return cookie_token, None

    query_token = websocket.query_params.get("token")
    if query_token:
        logger.warning(
            "WS-Auth via Query-Parameter (deprecated) — Client sollte auf "
            "Sec-WebSocket-Protocol oder Cookie umstellen. Pfad: %s",
            websocket.url.path,
        )
        return query_token, None

    return None, None


async def _authenticate_ws(websocket: WebSocket) -> tuple[int, str | None]:
    """WebSocket-Verbindung authentifizieren.

    Rückgabe: `(user_id, subprotocol_to_ack)` — der Aufrufer muss
    `subprotocol_to_ack` an `websocket.accept(subprotocol=…)` weitergeben,
    sonst schlägt der Handshake im Browser fehl (RFC 6455).

    Validiert: Origin (falls ein Browser ihn schickt), gültiges JWT, kein
    Refresh-Token, User aktiv, Token nicht widerrufen.
    """
    origin = websocket.headers.get("origin")
    if origin is not None and origin.rstrip("/") not in settings.cors_origins:
        await websocket.close(code=4003, reason="Origin nicht erlaubt")
        raise UnauthorizedError("WebSocket-Origin nicht erlaubt")

    token, ack = _extract_ws_token(websocket)
    if not token:
        await websocket.close(code=4001, reason="Token fehlt")
        raise UnauthorizedError("Token fehlt")

    try:
        payload = decode_access_token(token)
    except Exception:
        await websocket.close(code=4001, reason="Ungültiger Token")
        raise UnauthorizedError("Ungültiger Token")

    if payload.get("type") == "refresh":
        await websocket.close(code=4001, reason="Refresh-Token nicht erlaubt")
        raise UnauthorizedError("Refresh-Token nicht für WebSocket erlaubt")

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        await websocket.close(code=4001, reason="Ungültiger Token")
        raise UnauthorizedError("Ungültiger Token")

    # User aus DB laden, Status und Token-Hash prüfen
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()

        if user is None or not user.is_active:
            await websocket.close(code=4001, reason="Benutzer ungültig")
            raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")

        if user.current_token_hash:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            if token_hash != user.current_token_hash:
                await websocket.close(code=4001, reason="Token widerrufen")
                raise UnauthorizedError("Token wurde widerrufen")

    return user_id, ack


async def _authorize_container_access(
    websocket: WebSocket,
    user_id: int,
    container_id: str,
    required_permission: str,
) -> Server | None:
    """Autorisierung nach `_authenticate_ws`: prüft, ob der User Zugriff auf den
    Container hat, indem der Server via `container_id` geladen und die
    Org-Zugehörigkeit + erforderliche Permission verifiziert werden.

    Bei Ablehnung wird die WebSocket-Verbindung mit passendem Code geschlossen
    und `None` zurückgegeben — der Aufrufer sollte dann sofort `return`.

    Muss NACH `await websocket.accept()` aufgerufen werden, damit Close-Codes
    (4xxx) im Handshake transportiert werden können.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(Server).where(Server.container_id == container_id)
        )
        server = result.scalar_one_or_none()
        if server is None:
            await websocket.close(code=4404, reason="Server nicht gefunden")
            return None

        user_res = await db.execute(select(User).where(User.id == user_id))
        user = user_res.scalar_one_or_none()
        if user is None or not user.is_active:
            await websocket.close(code=4001, reason="Benutzer ungültig")
            return None

        # S6 (2026-07-25): Vorher lief die Prüfung über `has_permission` mit
        # `membership.legacy_role`. Diese Property bildet **jede** Custom- oder
        # Template-Rolle pauschal auf "member" ab — Rollen unterhalb von
        # Mitglied (z. B. "Gast" mit nur `server.view`, oder "Billing" ganz ohne
        # Server-Rechte) bekamen dadurch die vollen Member-Rechte und konnten
        # hier `server.logs` ziehen, also die Live-Logs jedes Servers der Org
        # mitlesen. Jetzt derselbe Resolver wie überall sonst.
        perms = await resolve_permissions(db, user, server.org_id)
        if perms.role_id is None and not perms.is_super_admin:
            await websocket.close(code=4403, reason="Kein Mitglied der Organisation")
            return None

        if not perms.has(required_permission):
            await websocket.close(
                code=4403,
                reason=f"Keine Berechtigung: {required_permission}",
            )
            return None

    return server


@router.websocket("/ws/logs/{container_id}")
async def ws_logs(websocket: WebSocket, container_id: str) -> None:
    """Live-Log-Streaming für einen Container.

    Erfordert `server.logs`-Recht in der Org des Servers (Super-Admin bypass).
    Ohne Autorisierung würde jeder authentifizierte User Logs beliebiger
    Container fremder Orgs sehen — Cross-Tenant-Datenleak.
    """
    # Authentifizierung VOR accept() - bei Fehler wird Connection mit Code 4001 geschlossen
    user_id, ws_subprotocol = await _authenticate_ws(websocket)
    await websocket.accept(subprotocol=ws_subprotocol)

    # Autorisierung: prüft Server-Existenz + Org-Membership + Permission.
    log_server = await _authorize_container_access(websocket, user_id, container_id, "server.logs")
    if log_server is None:
        return
    base_url = docker_url(log_server.node_id)

    # Initiale Logs senden — wenn der Client schon weg ist, brechen wir ab.
    try:
        history = await asyncio.to_thread(get_container_logs, container_id, 100, base_url=base_url)
    except Exception:
        history = None
    if history:
        if not await _safe_send(websocket, history):
            return

    # Live-Stream via Docker-API — ein Producer-Thread pumpt in eine Queue,
    # die async-Schleife liest direkt daraus (siehe _forward_log_stream).
    client = get_docker_client(base_url)
    try:
        container = client.containers.get(container_id)
        log_stream = container.logs(stream=True, follow=True, timestamps=True, tail=0)
        await _forward_log_stream(websocket, log_stream)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("ws_logs Fehler für %s: %s", container_id, exc)
    finally:
        client.close()


@router.websocket("/ws/console/{container_id}")
async def ws_console(websocket: WebSocket, container_id: str) -> None:
    """Interaktive RCON-Konsole für Spielserver.

    Erfordert `server.console`-Recht in der Org (Super-Admin bypass).
    Ein früherer `docker exec /bin/sh`-Fallback wurde entfernt: er hat
    beliebige Bytes vom Client in einen tty-Shell-Socket gepipt und war
    in Kombination mit dem gemounteten Docker-Socket ein direkter
    Host-RCE-Vektor.
    """
    # Authentifizierung VOR accept() - bei Fehler wird Connection mit Code 4001 geschlossen
    user_id, ws_subprotocol = await _authenticate_ws(websocket)
    await websocket.accept(subprotocol=ws_subprotocol)

    # Autorisierung: prüft Server-Existenz + Org-Membership + Permission.
    server = await _authorize_container_access(
        websocket, user_id, container_id, "server.console"
    )
    if server is None:
        return

    # Befehlskanal aus Template + game_config ermitteln (zentral in
    # services/rcon_config, protokollbewusst: source | http | stdin).
    rcon = None
    try:
        factory = get_async_session_factory()
        async with factory() as tmpl_db:
            template = await get_effective_template(
                tmpl_db, server.template_name, server.org_id
            )
        rcon = resolve_rcon(template, server)
    except Exception as e:
        logger.warning("Konnte RCON-Config nicht laden: %s", e)

    if rcon is None or not rcon.available:
        # Kein Shell-Fallback: ohne konfigurierten Befehlskanal gibt es
        # keine sichere Konsole (K2).
        await _safe_send(
            websocket,
            "[NexusPanel] Konsole nicht verfügbar: dieser Server hat keinen "
            "konfigurierten Befehlskanal (RCON).\n",
        )
        await websocket.close(code=4403, reason="RCON nicht konfiguriert")
        return

    target = await asyncio.to_thread(rcon.target_for, server)
    await _rcon_console(websocket, container_id, target)


async def _rcon_console(
    websocket: WebSocket,
    container_id: str,
    target: RconTarget,
) -> None:
    """Konsole: Log-Stream + Befehle über den Adapter des Templates."""
    # Log-Stream im Hintergrund
    client = get_docker_client(target.base_url)
    log_stream = None
    try:
        container = client.containers.get(container_id)
        # Letzte Logs senden
        history = container.logs(tail=80, timestamps=True)
        if history:
            if not await _safe_send(websocket, history.decode("utf-8", errors="replace")):
                client.close()
                return

        log_stream = container.logs(stream=True, follow=True, timestamps=True, tail=0)
    except Exception as exc:
        # M4: interne Fehlerdetails NUR ins Server-Log, nicht zum WS-Client.
        # `str(exc)` konnte Pfade, Docker-Interna oder Config-Fetzen enthalten.
        logger.warning("ws_console: Log-Stream nicht verfügbar (%s)", exc)
        if not await _safe_send(websocket, "[NexusPanel] Log-Stream nicht verfügbar.\n"):
            client.close()
            return

    _channel = {
        "source": "RCON-Konsole",
        "http": "HTTP-Konsole",
        "stdin": "Container-Konsole (stdin)",
    }.get(target.protocol, "Konsole")
    if not await _safe_send(websocket, f"[NexusPanel] {_channel} bereit. Befehle werden direkt an den Server gesendet.\n"):
        client.close()
        return

    async def stream_logs() -> None:
        """Logs im Hintergrund streamen (Producer-Thread + Queue)."""
        if not log_stream:
            return
        try:
            await _forward_log_stream(websocket, log_stream)
        except Exception as exc:
            logger.debug("RCON-Log-Stream beendet: %s", exc)

    async def handle_commands() -> None:
        """Befehle vom WebSocket empfangen und per RCON senden."""
        while True:
            try:
                message = await websocket.receive_text()
                cmd = message.strip()
                if not cmd:
                    continue

                try:
                    response = await execute_command(target, cmd)
                    if response:
                        if not await _safe_send(websocket, f"[RCON] {response}\n"):
                            break
                    else:
                        if not await _safe_send(websocket, f"[RCON] Befehl ausgeführt: {cmd}\n"):
                            break
                except RconError as e:
                    if not await _safe_send(websocket, f"[RCON-Fehler] {e}\n"):
                        break

            except WebSocketDisconnect:
                break
            except Exception:
                break

    try:
        await asyncio.gather(stream_logs(), handle_commands(), return_exceptions=True)
    finally:
        client.close()




@router.websocket("/ws/events")
async def ws_events(websocket: WebSocket) -> None:
    """Zentraler Ereigniskanal: eine Verbindung je Browser-Tab.

    Der Client abonniert Topics (`user:`, `org:`, `server:`, `ticket:`);
    **jedes Abo wird serverseitig geprüft**. Abgelehnte Topics werden mit
    `denied` beantwortet und nicht ins Abo aufgenommen — ohne diese Prüfung
    könnte jeder Angemeldete fremde Tickets mitlesen.

    Abos werden alle `_RECHECK_SECONDS` erneut geprüft, damit ein entzogenes
    Recht nicht bis zum Verbindungsende weiterwirkt.
    """
    user_id, ack = await _authenticate_ws(websocket)
    await websocket.accept(subprotocol=ack)

    subscription = events.subscribe()
    factory = get_async_session_factory()

    async def handle_client() -> None:
        """Abo-Wünsche entgegennehmen, bis der Client geht."""
        while True:
            message = await websocket.receive_json()
            action = message.get("action")
            raw_topics = message.get("topics")
            if not isinstance(raw_topics, list):
                continue
            topics = [t for t in raw_topics if isinstance(t, str)]

            if action == "subscribe":
                accepted: list[str] = []
                free_slots = _MAX_TOPICS - len(subscription.topics)
                async with factory() as db:
                    for topic in topics[: max(free_slots, 0)]:
                        if await may_subscribe(db, user_id, topic):
                            subscription.subscribe(topic)
                            accepted.append(topic)
                        else:
                            logger.info(
                                "Abo abgelehnt: user=%s topic=%s", user_id, topic
                            )
                            await _safe_send(
                                websocket,
                                json.dumps({"type": "denied", "topic": topic}),
                            )
                await _safe_send(
                    websocket,
                    json.dumps({"type": "subscribed", "topics": accepted}),
                )
            elif action == "unsubscribe":
                for topic in topics:
                    subscription.unsubscribe(topic)

    async def pump_events() -> None:
        """Ereignisse aus der Queue an den Client schieben."""
        while True:
            event = await subscription.queue.get()
            if subscription.needs_resync:
                subscription.needs_resync = False
                if not await _safe_send(websocket, json.dumps({"type": "resync"})):
                    return
            if not await _safe_send(websocket, json.dumps(event)):
                return

    async def recheck_topics() -> None:
        """Entzogene Rechte wirken spätestens nach `_RECHECK_SECONDS`."""
        while True:
            await asyncio.sleep(_RECHECK_SECONDS)
            if not subscription.topics:
                continue
            async with factory() as db:
                for topic in list(subscription.topics):
                    if not await may_subscribe(db, user_id, topic):
                        subscription.unsubscribe(topic)
                        logger.info(
                            "Abo entzogen (Recht weggefallen): user=%s topic=%s",
                            user_id,
                            topic,
                        )
                        await _safe_send(
                            websocket, json.dumps({"type": "denied", "topic": topic})
                        )

    async def heartbeat() -> None:
        """Alle 30 s ein Ping. Zwei Fehlschläge in Folge beenden die Verbindung."""
        misses = 0
        while True:
            await asyncio.sleep(_PING_SECONDS)
            if await _safe_send(websocket, json.dumps({"type": "ping"})):
                misses = 0
                continue
            misses += 1
            if misses >= 2:
                return

    tasks = [
        asyncio.create_task(handle_client()),
        asyncio.create_task(pump_events()),
        asyncio.create_task(recheck_topics()),
        asyncio.create_task(heartbeat()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
        # Sammeln, damit keine "Task was destroyed but it is pending"-Warnung
        # im Log landet und die Subscription sicher abgeräumt ist.
        await asyncio.gather(*tasks, return_exceptions=True)
        subscription.close()
