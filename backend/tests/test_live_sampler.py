"""Live-Sampler: 30-Minuten-Verlauf der Ressourcen für den Monitoring-Tab."""

import time

import pytest

from sqlalchemy import event

from app.models.base import get_engine
from app.services import events, live_sampler

from tests.conftest import add_member, make_org, make_server, make_user, session_headers

STATS = {"cpu_percent": 12.5, "cpu_cores": 0.5, "cpu_limit": 4, "memory_usage_mb": 800.0,
         "memory_limit_mb": 2048.0, "status": "running"}


@pytest.fixture(autouse=True)
def _leerer_verlauf():
    live_sampler._history.clear()
    live_sampler._latest.clear()
    live_sampler._cpu_counters.clear()
    yield
    live_sampler._history.clear()
    live_sampler._latest.clear()
    live_sampler._cpu_counters.clear()


async def test_verlauf_wird_ohne_zuschauer_gesammelt_und_altert_aus(client, db, monkeypatch):
    org = await make_org(db, "alpha")
    andere_org = await make_org(db, "beta")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    laeuft = await make_server(db, org, "s1")
    steht = await make_server(db, org, "s2", status="stopped")
    oid, andere_oid, sid, steht_id = org.id, andere_org.id, laeuft.id, steht.id
    monkeypatch.setattr("app.services.docker.get_container_stats_once", lambda cid, **kw: (dict(STATS), (1, 1)))
    spieler_abfragen = []

    async def fetch_players(db, server):
        spieler_abfragen.append(server.id)
        return []

    monkeypatch.setattr("app.services.players_service.fetch_players", fetch_players)
    sub = events.subscribe()
    sub.subscribe(f"server:{sid}")

    [laufend] = await live_sampler.running_servers()
    assert laufend.id == sid
    await live_sampler.sample_server(laufend, with_players=False)  # niemand sieht zu: kein RCON
    await live_sampler.sample_server(steht)                        # gestoppt: kein Messpunkt
    assert spieler_abfragen == [] and live_sampler.stats_history(steht_id) == []
    await live_sampler.sample_server(laufend)
    assert spieler_abfragen == [sid]

    kopf = session_headers(owner)
    resp = await client.get(f"/api/orgs/{oid}/servers/{sid}/stats/history", headers=kopf)
    assert resp.status_code == 200, resp.text
    punkte = resp.json()
    assert [(p["cpu_percent"], p["memory_usage_mb"]) for p in punkte] == [(12.5, 800.0)] * 2
    assert abs(punkte[-1]["t"] - time.time() * 1000) < 5000
    # Das Live-Ereignis trägt denselben Zeitstempel — daran erkennt der Browser Dopplungen.
    ereignis = sub.queue.get_nowait()
    sub.close()
    assert ereignis["type"] == "server.stats" and ereignis["data"]["t"] == punkte[0]["t"]

    # Älter als 30 Minuten fällt heraus.
    live_sampler._history[sid].appendleft({"t": punkte[0]["t"] - 31 * 60 * 1000, "cpu_percent": 1, "memory_usage_mb": 1})
    assert live_sampler.stats_history(sid) == punkte

    # Über eine fremde Org oder für einen unbekannten Server gibt es nichts.
    resp = await client.get(f"/api/orgs/{andere_oid}/servers/{sid}/stats/history", headers=kopf)
    assert resp.status_code in (403, 404), resp.text
    resp = await client.get(f"/api/orgs/{oid}/servers/99999/stats/history", headers=kopf)
    assert resp.status_code == 404, resp.text


async def test_fehlmessung_und_haengende_messung_ergeben_keinen_punkt(db, monkeypatch):
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1")
    sid = server.id
    sub = events.subscribe()
    sub.subscribe(f"server:{sid}")

    # So meldet die Messung einen Fehler: lauter Nullen, kein Wurf.
    fehler = {"cpu_percent": 0, "cpu_cores": 0, "cpu_limit": 0, "memory_usage_mb": 0, "memory_limit_mb": 0, "status": "error"}
    monkeypatch.setattr("app.services.docker.get_container_stats_once", lambda cid, **kw: (fehler, None))
    await live_sampler.sample_server(server, with_players=False)
    assert live_sampler.stats_history(sid) == [] and sub.queue.empty()

    # Hängt Docker (Node ohne Tunnel), wartet der Takt nicht darauf.
    monkeypatch.setattr(live_sampler, "STATS_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(
        "app.services.docker.get_container_stats_once", lambda cid, **kw: time.sleep(0.5) or (dict(STATS), (1, 1))
    )
    start = time.monotonic()
    await live_sampler.sample_server(server, with_players=False)
    sub.close()
    assert time.monotonic() - start < 0.4 and live_sampler.stats_history(sid) == []


async def test_cpu_aus_zaehlern_desselben_containers(db, monkeypatch):
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1")
    sid = server.id
    aufrufe = []

    def einzelmessung(cid, *, base_url=None, cpu_limit=None, previous=None):
        aufrufe.append((cid, previous))
        zaehler = (len(aufrufe) * 100, len(aufrufe) * 1000)
        return (None if previous is None else dict(STATS)), zaehler

    monkeypatch.setattr("app.services.docker.get_container_stats_once", einzelmessung)
    await live_sampler.sample_server(server, with_players=False)  # erste Messung: noch kein CPU-Wert, kein Punkt
    assert live_sampler.stats_history(sid) == [] and live_sampler.latest_stats(sid) is None
    await live_sampler.sample_server(server, with_players=False)
    assert len(live_sampler.stats_history(sid)) == 1
    # Container neu erstellt: neue ID, die alten Zähler gelten nicht mehr.
    alte_id = server.container_id
    server.container_id = "neu"
    await db.commit()
    await live_sampler.sample_server(server, with_players=False)
    assert aufrufe == [(alte_id, None), (alte_id, (100, 1000)), ("neu", None)]


async def test_stats_endpunkt_nimmt_frische_messung_statt_docker(client, db, monkeypatch):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "s1")
    oid, sid = org.id, server.id
    kopf = session_headers(owner)
    monkeypatch.setattr("app.services.docker.get_container_stats_once", lambda cid, **kw: (dict(STATS), (1, 1)))
    await live_sampler.sample_server(server, with_players=False)

    docker_abfragen = []

    def langsam(cid, **kw):
        docker_abfragen.append(cid)
        return dict(STATS, cpu_percent=99.0)

    monkeypatch.setattr("app.api.stats.get_container_stats", langsam)
    resp = await client.get(f"/api/orgs/{oid}/servers/{sid}/stats", headers=kopf)
    assert resp.status_code == 200, resp.text
    assert resp.json() == live_sampler._latest[sid] and resp.json()["memory_limit_mb"] == 2048.0
    assert docker_abfragen == []

    # Zu alte Messung (Sampler steht, Backend frisch gestartet): wieder direkt bei Docker fragen.
    live_sampler._latest[sid]["t"] -= (live_sampler.LATEST_MAX_AGE_SECONDS + 1) * 1000
    resp = await client.get(f"/api/orgs/{oid}/servers/{sid}/stats", headers=kopf)
    assert resp.json()["cpu_percent"] == 99.0 and len(docker_abfragen) == 1

    # Gestoppter Server: die letzte Messung von eben gilt nicht mehr.
    live_sampler._latest[sid]["t"] = int(time.time() * 1000)
    server.status = "stopped"
    await db.commit()
    resp = await client.get(f"/api/orgs/{oid}/servers/{sid}/stats", headers=kopf)
    assert resp.json()["cpu_percent"] == 99.0 and len(docker_abfragen) == 2


async def test_takt_liest_die_server_mit_einer_abfrage(db, monkeypatch):
    org = await make_org(db, "alpha")
    for name in ("s1", "s2", "s3"):
        await make_server(db, org, name)
    await make_server(db, org, "s4", status="stopped")
    monkeypatch.setattr("app.services.docker.get_container_stats_once", lambda cid, **kw: (dict(STATS), (1, 1)))
    abfragen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        abfragen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    try:
        servers = await live_sampler.running_servers()
        for server in servers:
            await live_sampler.sample_server(server, with_players=False)
    finally:
        event.remove(sync, "before_cursor_execute", mitschreiben)

    # Eine Abfrage für alle laufenden Server, keine weitere je Server.
    assert len([a for a in abfragen if a.lstrip().startswith("select")]) == 1, abfragen
    assert sorted(s.name for s in servers) == ["s1", "s2", "s3"]
    assert all(len(live_sampler.stats_history(s.id)) == 1 for s in servers)
