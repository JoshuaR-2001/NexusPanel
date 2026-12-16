"""Live-Ereignisse: Abo-Rechte, Server-Ereignisse, Umzugsfortschritt."""

import asyncio

import pytest

from app.services import events, migration
from app.services.event_topics import may_subscribe, publish_server_event

from tests.conftest import add_member, make_org, make_server, make_user, session_headers


@pytest.fixture
def abo():
    """Ein Abo auf beliebige Topics; liefert die empfangenen Ereignisse."""
    sub = events.subscribe()
    empfangen = []

    def topics(*names):
        for name in names:
            sub.subscribe(name)

    def lesen():
        while not sub.queue.empty():
            empfangen.append(sub.queue.get_nowait())
        return empfangen

    yield topics, lesen
    sub.close()


async def test_super_admin_may_subscribe_without_membership(db):
    """Der Betreiber hat keine Org-Mitgliedschaft — Live-Ereignisse braucht er trotzdem."""
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1")
    chef = await make_user(db, "chef", global_role="super_admin")
    mitglied = await make_user(db, "mitglied")
    await add_member(db, mitglied, org)
    fremd = await make_user(db, "fremd")
    mod = await make_user(db, "mod", global_role="super_mod")
    inaktiv = await make_user(db, "weg", global_role="super_admin", active=False)

    for topic in (f"org:{org.id}", f"server:{server.id}"):
        assert await may_subscribe(db, chef.id, topic) is True
        assert await may_subscribe(db, mitglied.id, topic) is True
        assert await may_subscribe(db, fremd.id, topic) is False
        assert await may_subscribe(db, mod.id, topic) is False        # wie bei den REST-Endpunkten
        assert await may_subscribe(db, inaktiv.id, topic) is False

    assert await may_subscribe(db, chef.id, "server:99999") is False    # gibt es nicht
    assert await may_subscribe(db, chef.id, f"user:{mitglied.id}") is False  # persönlich bleibt persönlich
    assert await may_subscribe(db, chef.id, f"user:{chef.id}") is True
    assert await may_subscribe(db, chef.id, "quatsch:1") is False


async def test_server_events_reach_server_and_org_topic(db, abo):
    topics, lesen = abo
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1", container_id="neu42")
    topics(f"org:{org.id}", f"server:{server.id}")

    publish_server_event(server, "server.updated")
    got = lesen()
    assert sorted(e["topic"] for e in got) == sorted([f"org:{org.id}", f"server:{server.id}"])
    assert {e["type"] for e in got} == {"server.updated"}
    assert got[0]["data"]["container_id"] == "neu42" and got[0]["data"]["server_id"] == server.id


async def test_action_and_delete_publish_events(client, db, abo, monkeypatch):
    topics, lesen = abo
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "s1", status="stopped")
    sid, oid = server.id, org.id
    topics(f"org:{oid}")
    monkeypatch.setattr("app.api.containers.start_container", lambda cid, **kw: True)
    monkeypatch.setattr("app.api.containers.remove_container", lambda cid, **kw: True)
    monkeypatch.setattr("app.api.containers.get_panel_status", lambda cid, **kw: "running")
    kopf = session_headers(owner)

    resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/action", headers=kopf, json={"action": "start"})
    assert resp.status_code == 200, resp.text
    assert [(e["type"], e["data"]["status"]) for e in lesen()] == [("server.status", "starting"), ("server.status", "running")]

    resp = await client.delete(f"/api/orgs/{oid}/servers/{sid}", headers=kopf)
    assert resp.status_code == 204, resp.text
    assert lesen()[-1]["type"] == "server.deleted" and lesen()[-1]["data"]["server_id"] == sid


async def test_migration_progress_is_published_and_readable(client, db, abo):
    topics, lesen = abo
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "s1")
    sid, oid = server.id, org.id
    topics(f"server:{sid}")
    url = f"/api/orgs/{oid}/servers/{sid}/migration"
    kopf = session_headers(owner)

    assert (await client.get(url, headers=kopf)).json() == {"active": False, "step": None, "percent": 0}

    server.status = "migrating"
    await db.commit()
    migration._publish(server, "stopping")
    report = migration._progress_reporter(asyncio.get_running_loop(), server, "/data", 1, 1)
    await asyncio.to_thread(report, "copying", 0, None)
    await asyncio.to_thread(report, "copying", 5_000_000, None)        # < 1 s später: gedrosselt
    await asyncio.to_thread(report, "verifying", 2_500_000, 5_000_000)  # neue Phase: sofort
    await asyncio.sleep(0.05)

    stand = [(e["data"]["step"], e["data"]["percent"]) for e in lesen()]
    assert stand == [("stopping", 2), ("copying", 12.0), ("verifying", 76.0)]
    aktuell = (await client.get(url, headers=kopf)).json()
    assert (aktuell["active"], aktuell["step"], aktuell["percent"]) == (True, "verifying", 76.0)
    assert aktuell["bytes_done"] == 2_500_000 and aktuell["bytes_total"] == 5_000_000

    migration._publish(server, "done")
    assert migration.get_progress(sid) is None
    assert lesen()[-1]["data"]["percent"] == 100
