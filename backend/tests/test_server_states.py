"""Zwischenzustände starting/stopping/restarting: Endpunkt, Wächter, Abgleich."""

from types import SimpleNamespace

import pytest

from app.models.server import Server
from app.services import docker_events, events, node_monitor
from app.services import nodes as nodes_service
from app.services.docker import panel_status

from tests.conftest import add_member, make_org, make_server, make_user, session_headers


@pytest.fixture
def org_abo():
    sub = events.subscribe()

    def lesen():
        out = []
        while not sub.queue.empty():
            out.append(sub.queue.get_nowait())
        return [e["data"]["status"] for e in out if e["type"] == "server.status"]

    yield sub, lesen
    sub.close()


def _container(status, health=None):
    state = {"Health": {"Status": health}} if health else {}
    return SimpleNamespace(status=status, attrs={"State": state})


def test_panel_status_maps_health():
    assert panel_status(_container("running", "starting")) == "starting"
    assert panel_status(_container("running", "healthy")) == "running"
    assert panel_status(_container("running")) == "running"
    assert panel_status(_container("exited")) == "stopped"
    assert panel_status(_container("restarting")) is None


async def _setup(db, status="running"):
    org = await make_org(db, "zw")
    owner = await make_user(db, "zw-owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "s1", status=status)
    return org.id, server.id, session_headers(owner)


async def test_restart_reports_transition_before_docker_and_ends_starting(client, db, org_abo, monkeypatch):
    sub, lesen = org_abo
    oid, sid, kopf = await _setup(db)
    sub.subscribe(f"server:{sid}")
    im_docker = []

    def restart(cid, **kw):
        # Während Docker arbeitet: Zwischenzustand schon gemeldet, Server gesperrt.
        im_docker.append((lesen(), sid in docker_events.actions_in_flight))
        return True

    monkeypatch.setattr("app.api.containers.restart_container", restart)
    monkeypatch.setattr("app.api.containers.get_panel_status", lambda cid, **kw: "starting")

    resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/action", headers=kopf, json={"action": "restart"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "starting"
    assert im_docker == [(["restarting"], True)]
    assert lesen() == ["starting"]
    assert sid not in docker_events.actions_in_flight
    db.expire_all()
    assert (await db.get(Server, sid)).status == "starting"


async def test_second_action_while_busy_is_rejected(client, db, monkeypatch):
    oid, sid, kopf = await _setup(db)
    aufrufe = []
    monkeypatch.setattr("app.api.containers.stop_container", lambda cid, **kw: aufrufe.append(cid) or True)
    docker_events.actions_in_flight.add(sid)
    try:
        resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/action", headers=kopf, json={"action": "stop"})
    finally:
        docker_events.actions_in_flight.discard(sid)
    assert resp.status_code == 409
    assert aufrufe == []


async def test_failed_docker_call_leaves_no_transition(client, db, monkeypatch):
    oid, sid, kopf = await _setup(db)

    def kaputt(cid, **kw):
        raise RuntimeError("docker weg")

    monkeypatch.setattr("app.api.containers.stop_container", kaputt)
    resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/action", headers=kopf, json={"action": "stop"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "error"
    assert sid not in docker_events.actions_in_flight
    db.expire_all()
    assert (await db.get(Server, sid)).status == "error"


def _event(action, cid="c0ffee"):
    return {"Action": action, "Actor": {"ID": cid, "Attributes": {}}}


async def _status(db, sid):
    db.expire_all()
    return (await db.get(Server, sid)).status


async def test_watcher_kill_start_health(db, monkeypatch):
    _, sid, _ = await _setup(db)
    monkeypatch.setattr(docker_events, "get_panel_status", lambda cid, **kw: "starting")

    await docker_events.handle_container_event(_event("kill"))
    assert await _status(db, sid) == "running"           # kill allein: speichert noch
    await docker_events.handle_container_event(_event("die"))
    assert await _status(db, sid) == "stopped"
    await docker_events.handle_container_event(_event("health_status: healthy"))
    assert await _status(db, sid) == "stopped"           # spätes Health-Ereignis weckt nicht auf
    await docker_events.handle_container_event(_event("start"))
    assert await _status(db, sid) == "starting"          # Healthcheck noch nicht grün
    await docker_events.handle_container_event(_event("health_status: healthy"))
    assert await _status(db, sid) == "running"


async def test_watcher_leaves_server_with_running_action_alone(db):
    _, sid, _ = await _setup(db, status="stopping")
    docker_events.actions_in_flight.add(sid)
    try:
        await docker_events.handle_container_event(_event("die"))
    finally:
        docker_events.actions_in_flight.discard(sid)
    assert await _status(db, sid) == "stopping"


async def test_reconcile_recovers_stuck_transition_but_not_running_action(db, monkeypatch):
    """Backend-Neustart mitten in einer Aktion: der Zwischenzustand löst sich im nächsten Abgleich."""
    node_id = (await nodes_service.ensure_local_node(db)).id
    org = await make_org(db, "haengt")
    haengt = Server(org_id=org.id, name="a", template_name="minecraft_java",
                    container_id="haengt", status="stopping", node_id=node_id)
    laeuft = Server(org_id=org.id, name="b", template_name="minecraft_java",
                    container_id="aktiv", status="restarting", node_id=node_id)
    db.add_all([haengt, laeuft])
    await db.commit()
    ids = (haengt.id, laeuft.id)

    monkeypatch.setattr(node_monitor, "_statuses_sync", lambda _url, cids: {c: "stopped" for c in cids})
    docker_events.actions_in_flight.add(ids[1])
    try:
        assert await node_monitor.reconcile_node(node_id) == 1
    finally:
        docker_events.actions_in_flight.discard(ids[1])
    assert await _status(db, ids[0]) == "stopped"
    assert await _status(db, ids[1]) == "restarting"


async def test_action_on_unreachable_server_is_refused_without_docker(client, db, monkeypatch):
    oid, sid, kopf = await _setup(db, status="unreachable")
    monkeypatch.setattr("app.api.containers.start_container", lambda *a, **kw: pytest.fail("Docker gerufen"))
    resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/action", headers=kopf, json={"action": "start"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NODE_UNREACHABLE"
    db.expire_all()
    assert (await db.get(Server, sid)).status == "unreachable"
