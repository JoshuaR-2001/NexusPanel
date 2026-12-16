"""Node-Überwachung und node-bezogene Docker-Ereignisse."""

from sqlalchemy import select

from app.models.node import (
    NODE_STATUS_DISABLED,
    NODE_STATUS_OFFLINE,
    NODE_STATUS_ONLINE,
    NODE_STATUS_PENDING,
    Node,
    Region,
)
from app.models.notification import Notification
from app.models.server import Server
from app.services import docker_events, node_monitor
from app.services import nodes as nodes_service

from tests.conftest import make_org, make_user


async def _remote(db, name, status):
    region = (await db.execute(select(Region))).scalars().first()
    node = Node(region_id=region.id, name=name, wg_ip=f"10.77.0.{len(name) + 10}", status=status)
    db.add(node)
    await db.commit()
    await db.refresh(node)
    return node.id


async def _status(db, node_id):
    db.expire_all()
    return (await db.execute(select(Node.status).where(Node.id == node_id))).scalar_one()


async def test_heartbeat_status_transitions_and_alerts(db, monkeypatch):
    await make_user(db, "chef", global_role="super_admin")
    local = (await nodes_service.ensure_local_node(db)).id
    await db.commit()
    online = await _remote(db, "war-online", NODE_STATUS_ONLINE)
    pending = await _remote(db, "neu", NODE_STATUS_PENDING)
    disabled = await _remote(db, "abgeschaltet", NODE_STATUS_DISABLED)

    antworten = {local: True, online: False, pending: False, disabled: True}
    gefragt = []

    async def fake_ping(node):
        gefragt.append(node.id)
        return antworten[node.id]

    monkeypatch.setattr(node_monitor, "ping_node", fake_ping)

    erreichbar = await node_monitor.check_nodes_once()
    assert disabled not in gefragt and disabled not in erreichbar
    assert await _status(db, local) == NODE_STATUS_ONLINE
    assert await _status(db, online) == NODE_STATUS_OFFLINE
    assert await _status(db, pending) == NODE_STATUS_PENDING      # nie verbunden: kein Alarm
    assert await _status(db, disabled) == NODE_STATUS_DISABLED

    meldungen = (await db.execute(select(Notification))).scalars().all()
    assert [m.title for m in meldungen] == ["Node nicht erreichbar"]

    # Zweiter Durchlauf: weiterhin weg → kein zweiter Alarm. Dann kommt er zurück.
    await node_monitor.check_nodes_once()
    antworten[online] = True
    antworten[pending] = True
    await node_monitor.check_nodes_once()
    assert await _status(db, online) == NODE_STATUS_ONLINE
    assert await _status(db, pending) == NODE_STATUS_ONLINE
    db.expire_all()
    titel = [m.title for m in (await db.execute(select(Notification).order_by(Notification.id))).scalars().all()]
    assert titel == ["Node nicht erreichbar", "Node wieder erreichbar"]


async def test_local_node_never_goes_offline(db, monkeypatch):
    local = (await nodes_service.ensure_local_node(db)).id
    await db.commit()

    async def fake_ping(node):
        return False

    monkeypatch.setattr(node_monitor, "ping_node", fake_ping)
    await node_monitor.check_nodes_once()
    assert await _status(db, local) == NODE_STATUS_ONLINE


async def test_event_from_other_node_is_ignored(db):
    org = await make_org(db, "alpha")
    local = (await nodes_service.ensure_local_node(db)).id
    await db.commit()
    ziel = await _remote(db, "ziel", NODE_STATUS_ONLINE)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java",
                    container_id="abc", status="running", node_id=ziel)
    db.add(server)
    await db.commit()
    server_id = server.id

    # „die“ vom ALTEN (lokalen) Node — z. B. Aufräumen nach einem Umzug
    await docker_events.handle_container_event({"Action": "die", "id": "abc"}, local)
    db.expire_all()
    assert (await db.execute(select(Server.status).where(Server.id == server_id))).scalar_one() == "running"

    await docker_events.handle_container_event({"Action": "die", "id": "abc"}, ziel)
    db.expire_all()
    assert (await db.execute(select(Server.status).where(Server.id == server_id))).scalar_one() == "stopped"


async def test_reconcile_recovers_error_status_of_running_container(db, monkeypatch):
    """Stopp-Versuch während der Unterbrechung → „error“, Container läuft aber weiter."""
    await nodes_service.ensure_local_node(db)
    org = await make_org(db, "Abgleich")
    node = await _remote(db, "slave", NODE_STATUS_ONLINE)
    laeuft = Server(org_id=org.id, name="a", template_name="minecraft_java",
                    container_id="laeuft", status="error", node_id=node)
    steht = Server(org_id=org.id, name="b", template_name="minecraft_java",
                   container_id="steht", status="error", node_id=node)
    db.add_all([laeuft, steht])
    await db.commit()
    ids = (laeuft.id, steht.id)

    monkeypatch.setattr(
        node_monitor, "_statuses_sync",
        lambda _url, cids: {c: "running" if c == "laeuft" else "stopped" for c in cids},
    )
    assert await node_monitor.reconcile_node(node) == 1
    db.expire_all()
    assert (await db.get(Server, ids[0])).status == "running"
    assert (await db.get(Server, ids[1])).status == "error"


def _event_156(action, cid, exit_code=None):
    """Ereignis wie von Docker 29 (API 1.56): kein `id`/`status`/`from` mehr, nur `Actor.ID`."""
    attributes = {"image": "itzg/minecraft-server", "name": "nexus-s1"}
    if exit_code is not None:
        attributes["exitCode"] = str(exit_code)
    return {
        "Type": "container", "Action": action, "scope": "local",
        "Actor": {"ID": cid, "Attributes": attributes},
        "time": 1764756000, "timeNano": 1764756000000000000,
    }


async def test_event_api_156_without_id_updates_status_and_reports_crash(db, monkeypatch):
    org = await make_org(db, "neu-format")
    server = Server(org_id=org.id, name="s", template_name="minecraft_java",
                    container_id="c" * 64, status="running")
    db.add(server)
    await db.commit()
    server_id = server.id

    gemeldet, abstuerze = [], []
    monkeypatch.setattr(docker_events.events, "publish", lambda topic, typ, payload: gemeldet.append(payload["status"]))

    async def fake_notify(_db, srv, code):
        abstuerze.append((srv.id, code))

    monkeypatch.setattr(docker_events, "_notify_crash", fake_notify)

    await docker_events.handle_container_event(_event_156("die", "c" * 64, exit_code=137))
    db.expire_all()
    assert (await db.get(Server, server_id)).status == "stopped"
    assert gemeldet == ["stopped", "stopped"]  # Server- und Org-Topic
    assert abstuerze == [(server_id, 137)]

    monkeypatch.setattr(docker_events, "get_panel_status", lambda cid, **kw: "running")
    await docker_events.handle_container_event(_event_156("start", "c" * 64))
    db.expire_all()
    assert (await db.get(Server, server_id)).status == "running"


async def test_reconcile_skips_server_changed_during_docker_query(db, monkeypatch):
    """Ändert eine Panel-Aktion den Server, während Docker abgefragt wird, gewinnt die Aktion."""
    await nodes_service.ensure_local_node(db)
    org = await make_org(db, "Wettlauf")
    node = await _remote(db, "slave", NODE_STATUS_ONLINE)
    server = Server(org_id=org.id, name="a", template_name="minecraft_java",
                    container_id="alt", status="running", node_id=node)
    db.add(server)
    await db.commit()
    server_id = server.id

    import asyncio

    from app.models.base import get_async_session_factory

    loop = asyncio.get_running_loop()

    async def neu_erstellt():
        async with get_async_session_factory()() as andere:
            (await andere.get(Server, server_id)).container_id = "neu"
            await andere.commit()

    def docker_sagt_gestoppt(_url, cids):
        # Während der Abfrage schreibt „Neu erstellen“ eine neue Container-ID.
        asyncio.run_coroutine_threadsafe(neu_erstellt(), loop).result(5)
        return {c: "stopped" for c in cids}

    monkeypatch.setattr(node_monitor, "_statuses_sync", docker_sagt_gestoppt)
    assert await node_monitor.reconcile_node(node) == 0
    db.expire_all()
    assert (await db.get(Server, server_id)).status == "running"


async def test_run_reconciles_every_reachable_node_each_round(monkeypatch):
    import asyncio

    stop = asyncio.Event()
    abgeglichen = []
    runden = 0

    async def fake_check():
        nonlocal runden
        runden += 1
        if runden == 2:
            stop.set()
        return {1: True, 2: False, 3: True}

    async def fake_reconcile(node_id):
        abgeglichen.append(node_id)
        return 0

    async def fake_listener(node_stop, *args):
        await node_stop.wait()

    async def nichts():
        return None

    from app.services import mc_routes

    monkeypatch.setattr(node_monitor, "check_nodes_once", fake_check)
    monkeypatch.setattr(node_monitor, "reconcile_node", fake_reconcile)
    monkeypatch.setattr(node_monitor, "run_docker_event_listener", fake_listener)
    monkeypatch.setattr(node_monitor, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(mc_routes, "sync_routes", nichts)

    await asyncio.wait_for(node_monitor.run(stop), 5)
    assert abgeglichen == [1, 3, 1, 3]


async def test_offline_node_marks_servers_unreachable_and_reconcile_restores(db, monkeypatch):
    """Node fällt aus → Server „unreachable“ (gemeldet an Org); wieder da → echter Zustand."""
    from app.services import events

    await nodes_service.ensure_local_node(db)
    org = await make_org(db, "Ausfall")
    node = await _remote(db, "slave", NODE_STATUS_ONLINE)
    laeuft = Server(org_id=org.id, name="a", template_name="minecraft_java",
                    container_id="laeuft", status="running", node_id=node)
    steht = Server(org_id=org.id, name="b", template_name="minecraft_java",
                   container_id="steht", status="stopped", node_id=node)
    umzug = Server(org_id=org.id, name="c", template_name="minecraft_java",
                   container_id="umzug", status="migrating", node_id=node)
    in_aktion = Server(org_id=org.id, name="d", template_name="minecraft_java",
                       container_id="aktion", status="stopping", node_id=node)
    db.add_all([laeuft, steht, umzug, in_aktion])
    await db.commit()
    ids = [laeuft.id, steht.id, umzug.id, in_aktion.id]

    erreichbar = {"ok": False}

    async def fake_ping(n):
        return n.is_local or erreichbar["ok"]

    monkeypatch.setattr(node_monitor, "ping_node", fake_ping)
    monkeypatch.setattr(docker_events, "actions_in_flight", {ids[3]})
    monkeypatch.setattr(node_monitor, "actions_in_flight", {ids[3]})
    sub = events.subscribe()
    sub.subscribe(f"org:{org.id}")

    async def status():
        db.expire_all()
        return [(await db.get(Server, i)).status for i in ids]

    try:
        await node_monitor.check_nodes_once()
        assert await status() == ["unreachable", "unreachable", "migrating", "stopping"]
        gemeldet = []
        while not sub.queue.empty():
            e = sub.queue.get_nowait()
            if e["type"] == "server.status":
                gemeldet.append((e["data"]["server_id"], e["data"]["status"]))
        assert sorted(gemeldet) == sorted([(ids[0], "unreachable"), (ids[1], "unreachable")])

        await node_monitor.check_nodes_once()  # weiter offline: nichts Neues zu melden
        assert sub.queue.empty()
    finally:
        sub.close()

    erreichbar["ok"] = True
    monkeypatch.setattr(
        node_monitor, "_statuses_sync",
        lambda _url, cids: {c: "running" if c == "laeuft" else "stopped" for c in cids},
    )
    assert (await node_monitor.check_nodes_once())[node] is True
    assert await node_monitor.reconcile_node(node) == 2
    assert (await status())[:3] == ["running", "stopped", "migrating"]


def test_statuses_sync_one_list_query_per_node(monkeypatch):
    """Statusabgleich: eine Listenabfrage je Node, kein inspect je Server."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    aufrufe = []
    liste = [
        {"Id": "a" * 64, "State": "running", "Status": "Up 1 hour (healthy)", "Health": {"Status": "healthy"}},
        {"Id": "b" * 64, "State": "running", "Status": "Up 5 seconds (health: starting)"},  # API < 1.52
        {"Id": "c" * 64, "State": "exited", "Status": "Exited (0) 2 minutes ago"},
        {"Id": "d" * 64, "State": "restarting", "Status": "Restarting (1) 1 second ago"},
    ]

    def containers(**kw):
        aufrufe.append(kw)
        return liste

    def kein_inspect(_cid):
        raise AssertionError("inspect je Container")

    @contextmanager
    def fake_client(base_url):
        yield SimpleNamespace(api=SimpleNamespace(containers=containers),
                              containers=SimpleNamespace(get=kein_inspect))

    monkeypatch.setattr(node_monitor, "docker_client", fake_client)
    ids = ["a" * 64, "b" * 12, "c" * 64, "d" * 64, "e" * 64]
    assert node_monitor._statuses_sync("tcp://x", ids) == {
        "a" * 64: "running", "b" * 12: "starting", "c" * 64: "stopped", "e" * 64: "stopped",
    }
    assert aufrufe == [{"all": True, "filters": {"id": ids}}]
