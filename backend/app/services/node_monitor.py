"""Überwachung der Nodes: Erreichbarkeit + ein Docker-Event-Listener je Node.

Ein Dauerläufer (`run`) prüft alle `HEARTBEAT_SECONDS` jeden nicht
deaktivierten Node per Docker-Ping, schreibt `status`/`last_seen_at` und sorgt
dafür, dass für jeden erreichbaren Node genau ein Event-Listener läuft. Der
lokale Node bekommt seinen Listener immer — ohne ihn gäbe es keinen
Server-Status (das ist das Verhalten vor dem Multi-Node-Umbau).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.base import get_async_session_factory
from app.models.node import (
    NODE_STATUS_DISABLED,
    NODE_STATUS_OFFLINE,
    NODE_STATUS_ONLINE,
    NODE_STATUS_PENDING,
    Node,
)
from app.models.user import User
from app.services.docker import docker_client, docker_url, panel_status_from_list
from app.services.docker_events import actions_in_flight, run_docker_event_listener

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 30
PING_TIMEOUT = 8


def _ping_sync(base_url: str | None) -> bool:
    try:
        with docker_client(base_url) as client:
            return bool(client.ping())
    except Exception:
        return False


async def ping_node(node: Node) -> bool:
    """Docker des Nodes erreichbar? Blockiert nie länger als PING_TIMEOUT."""
    base_url = None if node.is_local else docker_url(node.id)
    try:
        return await asyncio.wait_for(asyncio.to_thread(_ping_sync, base_url), PING_TIMEOUT)
    except asyncio.TimeoutError:
        return False


async def _notify_super_admins(db, title: str, message: str, node_id: int) -> None:
    from app.services.notifications import create_notification

    admins = (
        await db.execute(select(User.id).where(User.global_role == "super_admin", User.is_active.is_(True)))
    ).scalars().all()
    for user_id in admins:
        try:
            await create_notification(
                db, user_id=user_id, type="node_status", title=title, message=message,
                data={"node_id": node_id},
            )
        except Exception:
            logger.exception("Node-Benachrichtigung an User %s fehlgeschlagen", user_id)


# Server-Zustände, die der Abgleich mit Docker richtigstellt. „unreachable“ gehört dazu:
# Wird der Node wieder erreichbar, setzt die nächste Runde den echten Zustand.
RECONCILED = ("running", "stopped", "error", "starting", "stopping", "restarting", "unreachable")


async def _mark_unreachable(db, node_id: int) -> list[tuple[int, int]]:
    """Server eines offline Nodes auf „unreachable“ setzen. Liefert (server_id, org_id) der geänderten."""
    from app.models.server import Server

    servers = (
        await db.execute(
            select(Server).where(
                Server.node_id == node_id,
                Server.container_id.is_not(None),
                Server.status.in_([s for s in RECONCILED if s != "unreachable"]),
            )
        )
    ).scalars().all()
    changed = []
    for server in servers:
        if server.id in actions_in_flight:
            continue  # die Aktion scheitert am Node und setzt „error“; die nächste Runde holt den Server
        server.status = "unreachable"
        changed.append((server.id, server.org_id))
    return changed


def _publish_status(changed: list[tuple[int, int, str]]) -> None:
    from app.services import events
    from app.services.event_topics import topic_org, topic_server

    for server_id, org_id, status in changed:
        payload = {"server_id": server_id, "status": status, "at": datetime.now(timezone.utc).isoformat()}
        events.publish(topic_server(server_id), "server.status", payload)
        events.publish(topic_org(org_id), "server.status", payload)


async def check_nodes_once() -> dict[int, bool]:
    """Alle Nodes einmal prüfen und Status schreiben. Liefert {node_id: erreichbar}."""
    reachable: dict[int, bool] = {}
    unreachable: list[tuple[int, int, str]] = []
    factory = get_async_session_factory()
    async with factory() as db:
        nodes = (await db.execute(select(Node))).scalars().all()
        for node in nodes:
            if node.status == NODE_STATUS_DISABLED:
                continue
            ok = await ping_node(node)
            reachable[node.id] = ok
            previous = node.status
            if ok:
                node.status = NODE_STATUS_ONLINE
                node.last_seen_at = datetime.now(timezone.utc)
                if previous == NODE_STATUS_OFFLINE:
                    await _notify_super_admins(
                        db, "Node wieder erreichbar", f"Node „{node.name}“ ist wieder verbunden.", node.id
                    )
            elif previous == NODE_STATUS_ONLINE and not node.is_local:
                # Ein noch nie verbundener Node bleibt „pending“ — kein Alarm.
                node.status = NODE_STATUS_OFFLINE
                await _notify_super_admins(
                    db,
                    "Node nicht erreichbar",
                    f"Node „{node.name}“ antwortet nicht mehr. Server dort sind vom Panel aus "
                    "nicht steuerbar, laufen aber ggf. weiter.",
                    node.id,
                )
            elif previous not in (NODE_STATUS_PENDING, NODE_STATUS_OFFLINE) and not node.is_local:
                node.status = NODE_STATUS_OFFLINE
            if node.status == NODE_STATUS_OFFLINE:
                # In jeder Runde, nicht nur beim Wechsel: erfasst auch Server, die während
                # des Ausfalls auf den Node gekommen sind oder vor dem Update dort standen.
                unreachable += [(sid, oid, "unreachable") for sid, oid in await _mark_unreachable(db, node.id)]
        await db.commit()
    _publish_status(unreachable)  # erst nach dem Commit melden
    return reachable


def _statuses_sync(base_url: str | None, container_ids: list[str]) -> dict[str, str]:
    # Eine Listenabfrage statt ein inspect je Server. Fehlt ein Container in der
    # Liste, gibt es ihn nicht mehr → „stopped“ (wie bisher bei NotFound).
    with docker_client(base_url) as client:
        listed = client.api.containers(all=True, filters={"id": container_ids})
    result: dict[str, str] = {}
    for cid in container_ids:
        # Der id-Filter von Docker trifft auch Präfixe — so auch hier.
        entry = next((c for c in listed if c["Id"].startswith(cid)), None)
        state = panel_status_from_list(entry) if entry else "stopped"
        if state:
            result[cid] = state
    return result


async def reconcile_node(node_id: int) -> int:
    """Server-Status eines Nodes mit der Wirklichkeit abgleichen.

    Nötig, wenn ein Node (wieder) erreichbar wird: Was während der
    Unterbrechung gestartet oder gestorben ist, hat kein Ereignis geliefert.
    """
    from app.models.server import Server

    changed: list[tuple[int, int, str]] = []
    factory = get_async_session_factory()
    async with factory() as db:
        servers = (
            await db.execute(
                select(Server).where(Server.node_id == node_id, Server.container_id.is_not(None))
            )
        ).scalars().all()
        # „error“ gehört dazu: Ein Stopp-Versuch während der Unterbrechung schlägt fehl und
        # setzt den Status auf error, obwohl der Container unverändert weiterläuft.
        # Zwischenzustände auch: Bleibt einer liegen (Backend-Neustart mitten in einer
        # Aktion), holt ihn diese Runde zurück. Läuft die Aktion noch, setzt sie den Status.
        servers = [s for s in servers if s.status in RECONCILED]
        if not servers:
            return 0
        try:
            actual = await asyncio.wait_for(
                asyncio.to_thread(_statuses_sync, docker_url(node_id), [s.container_id for s in servers]), 60
            )
        except Exception:
            logger.warning("Status-Abgleich für Node %s fehlgeschlagen", node_id)
            return 0
        for server in servers:
            status = actual.get(server.container_id)
            if not status or status == server.status:
                continue
            # Die Docker-Abfrage dauert: Hat eine Panel-Aktion den Server inzwischen
            # umgeschrieben, ist ihr Stand neuer als unserer.
            gelesen = (server.status, server.container_id)
            await db.refresh(server)
            if (server.status, server.container_id) != gelesen or server.id in actions_in_flight:
                continue
            if server.status == "error" and status == "stopped":
                continue  # Fehlerzustand eines stehenden Servers bleibt sichtbar
            server.status = status
            changed.append((server.id, server.org_id, status))
        await db.commit()
    _publish_status(changed)  # erst nach dem Commit melden
    return len(changed)


async def run(stop: asyncio.Event) -> None:
    """Dauerläufer: Heartbeat + Listener-Verwaltung. Endet mit `stop`."""
    listeners: dict[int | None, tuple[asyncio.Task, asyncio.Event]] = {}

    # Lokaler Listener sofort — nicht erst nach dem ersten Heartbeat.
    local_stop = asyncio.Event()
    listeners[None] = (asyncio.create_task(run_docker_event_listener(local_stop)), local_stop)

    rounds = 0
    try:
        while not stop.is_set():
            try:
                reachable = await check_nodes_once()
                factory = get_async_session_factory()
                async with factory() as db:
                    remote = (
                        await db.execute(select(Node).where(Node.is_local.is_(False)))
                    ).scalars().all()
                wanted = {n.id for n in remote if reachable.get(n.id)}
                for node_id in wanted - set(listeners):
                    node_stop = asyncio.Event()
                    task = asyncio.create_task(
                        run_docker_event_listener(node_stop, node_id, docker_url(node_id))
                    )
                    listeners[node_id] = (task, node_stop)
                for node_id in [k for k in listeners if k is not None and k not in wanted]:
                    task, node_stop = listeners.pop(node_id)
                    node_stop.set()
                    task.cancel()
                # Sicherheitsnetz in jeder Runde, auch für den lokalen Node: Was der
                # Ereignisstrom verpasst (Backend-Neustart, Node-Ausfall, geändertes
                # Ereignisformat), ist so nach spätestens HEARTBEAT_SECONDS korrigiert.
                for node_id, ok in reachable.items():
                    if ok:
                        await reconcile_node(node_id)
                # Minecraft-Adressen von Servern auf Slaves im mc-router des Masters halten.
                from app.services.mc_routes import sync_routes
                await sync_routes()
                # Etwa stündlich: alte Quell-Volumes abgeschlossener Umzüge entfernen.
                rounds += 1
                # Etwa alle 5 Minuten den Soll-Stand der Peers nachmelden: Verliert der
                # wg-Dienst seine peers.json (neues Volume), blieben sonst alle Slaves
                # bis zum nächsten Backend-Neustart offline.
                if rounds % (300 // HEARTBEAT_SECONDS) == 0:
                    from app.services import wireguard
                    async with factory() as db:
                        await wireguard.sync_peers(db, strict=False)
                if rounds % (3600 // HEARTBEAT_SECONDS) == 1:
                    from app.services.migration import cleanup_leftovers
                    await cleanup_leftovers()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Node-Überwachung: Durchlauf fehlgeschlagen")
            try:
                await asyncio.wait_for(stop.wait(), timeout=HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                pass
    finally:
        for task, node_stop in listeners.values():
            node_stop.set()
            task.cancel()
        await asyncio.gather(*(t for t, _ in listeners.values()), return_exceptions=True)
