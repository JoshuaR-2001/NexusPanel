"""Punkt 19: kleine Schleifen-Abfragen — gleiche Werte, eine Abfrage statt einer je Rolle/Node/Server."""

import pytest
from sqlalchemy import event

from app.core.errors import AppError
from app.models.base import get_engine
from app.models.node import NODE_STATUS_ONLINE, Node, OrgRegion, Region
from app.models.server import Server
from app.services import nodes as nodes_service
from app.services import quota
from tests.conftest import add_member, make_org, make_user, session_headers


@pytest.fixture
def statements():
    gesehen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        gesehen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    yield gesehen
    event.remove(sync, "before_cursor_execute", mitschreiben)


def _von(statements, tabelle):
    return [s for s in statements if f"from {tabelle}" in s]


async def _server(db, org, name, *, cpu=1, ram=1024, node_id=None):
    s = Server(org_id=org.id, name=name, template_name="minecraft_java", cpu_limit=cpu,
               ram_limit_mb=ram, node_id=node_id, status="stopped")
    db.add(s)
    await db.commit()
    return s


async def test_rollenliste_zaehlt_mitglieder_in_einer_abfrage(client, db, statements):
    org = await make_org(db, "Org")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    for name in ("a", "b"):
        await add_member(db, await make_user(db, name), org, "viewer")
    statements.clear()

    resp = await client.get(f"/api/orgs/{org.id}/roles", headers=session_headers(owner))
    assert resp.status_code == 200, resp.text
    zahlen = {r["slug"]: r["member_count"] for r in resp.json()}
    assert zahlen["owner"] == 1 and zahlen["viewer"] == 2
    assert all(v == 0 for k, v in zahlen.items() if k not in ("owner", "viewer"))
    assert len(zahlen) > 2  # sonst prüft die Zählung unten nichts
    # vorher eine count()-Abfrage je Rolle
    zaehler = [s for s in statements if "count(" in s and "org_memberships" in s]
    assert len(zaehler) == 1, zaehler


async def test_org_limit_summiert_in_einer_abfrage(db, statements):
    org = await make_org(db, "Org")  # 10 Container, 16 CPU, 65536 MB
    fremd = await make_org(db, "Fremd")
    a = await _server(db, org, "a", cpu=10, ram=60000)
    await _server(db, org, "b", cpu=4, ram=1024)
    anderer = await _server(db, fremd, "x", cpu=1, ram=1)
    statements.clear()

    with pytest.raises(AppError, match="CPU-Limit"):
        await quota.check_org_limits(db, org, 3, 1)
    (abfrage,) = _von(statements, "servers")
    assert "sum(" in abfrage  # vorher alle Server-Objekte geladen und in Python summiert
    await quota.check_org_limits(db, org, 2, 512)
    with pytest.raises(AppError, match="RAM-Limit"):
        await quota.check_org_limits(db, org, 1, 5000)
    # eigener Server zählt beim Ändern nicht mit
    await quota.check_org_limits(db, org, 12, 64000, exclude_server_id=a.id)

    # Container-Limit: zählt nur, wenn der ausgenommene Server nicht zur Org gehört (Transfer)
    org.max_containers = 2
    await db.commit()
    await quota.check_org_limits(db, org, 0, 0, exclude_server_id=a.id)
    with pytest.raises(AppError, match="Container-Limit in Ziel-Org"):
        await quota.check_org_limits(db, org, 0, 0, exclude_server_id=anderer.id, count_label=" in Ziel-Org")


async def test_pick_node_eine_abfrage_je_kandidat(db, statements):
    org = await make_org(db, "Org")
    region = Region(slug="r", name="R", enabled=True)
    db.add(region)
    await db.flush()
    voll = Node(region_id=region.id, name="voll", wg_ip="10.77.9.2", status=NODE_STATUS_ONLINE,
                max_cpu_cores=4, max_ram_mb=4096)
    frei = Node(region_id=region.id, name="frei", wg_ip="10.77.9.3", status=NODE_STATUS_ONLINE,
                max_cpu_cores=4, max_ram_mb=8192)
    db.add_all([voll, frei])
    await db.commit()
    await _server(db, org, "a", cpu=3, ram=1024, node_id=voll.id)
    await _server(db, org, "b", cpu=1, ram=2048, node_id=frei.id)
    statements.clear()

    assert (await quota.pick_node(db, region, 2, 1024)).id == frei.id
    # vorher node_has_room + node_usage = zwei Summenabfragen je Kandidat
    assert len(_von(statements, "servers")) == 2, statements
    assert await quota.node_usage(db, frei) == (1, 2048)
    assert await quota.node_usage(db, frei, exclude_server_id=999) == (1, 2048)


async def test_admin_regionen_auslastung_gruppiert(client, db, statements):
    chef = await make_user(db, "chef", global_role="super_admin")
    local = await nodes_service.ensure_local_node(db)
    await db.commit()
    org = await make_org(db, "Org")
    region = Region(slug="nbg", name="NBG", enabled=True)
    db.add(region)
    await db.flush()
    slaves = [
        Node(region_id=region.id, name=f"n{i}", wg_ip=f"10.77.8.{i + 2}", status=NODE_STATUS_ONLINE)
        for i in range(3)
    ]
    db.add_all(slaves)
    await db.commit()
    await _server(db, org, "lokal", cpu=2, ram=2048, node_id=local.id)
    await _server(db, org, "altbestand", cpu=1, ram=512, node_id=None)  # zählt zum lokalen Node
    await _server(db, org, "s1", cpu=3, ram=3000, node_id=slaves[0].id)
    await _server(db, org, "s2", cpu=1, ram=1000, node_id=slaves[0].id)
    statements.clear()

    resp = await client.get("/api/admin/regions", headers=session_headers(chef))
    assert resp.status_code == 200, resp.text
    nodes = {n["name"]: n for r in resp.json()["regions"] for n in r["nodes"]}
    werte = {k: (v["server_count"], v["used_cpu_cores"], v["used_ram_mb"]) for k, v in nodes.items()}
    assert werte[local.name] == (2, 3, 2560)
    assert werte["n0"] == (2, 4, 4000)
    assert werte["n1"] == werte["n2"] == (0, 0, 0)
    # vorher zwei Abfragen je Node (Summe + Anzahl)
    assert len(_von(statements, "servers")) == 1, _von(statements, "servers")


async def test_org_regionen_nodes_in_einer_abfrage(client, db, statements):
    org = await make_org(db, "Org")
    local = await nodes_service.ensure_local_node(db)  # gibt bestehenden Orgs die Standard-Region
    await db.commit()
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    regionen = []
    for slug, status in (("an", NODE_STATUS_ONLINE), ("aus", "offline")):
        r = Region(slug=slug, name=slug.upper(), enabled=True)
        db.add(r)
        await db.flush()
        db.add(Node(region_id=r.id, name=slug, wg_ip=f"10.77.{r.id}.2", status=status))
        db.add(OrgRegion(org_id=org.id, region_id=r.id))
        regionen.append(r)
    await db.commit()
    statements.clear()

    resp = await client.get(f"/api/orgs/{org.id}/regions", headers=session_headers(owner))
    assert resp.status_code == 200, resp.text
    sicht = {r["slug"]: (r["available"], r["is_master"]) for r in resp.json()}
    assert sicht["an"] == (True, False)
    assert sicht["aus"] == (False, False)
    assert sicht[(await db.get(Region, local.region_id)).slug] == (True, True)
    # vorher eine Node-Abfrage je Region
    assert len(_von(statements, "nodes")) == 1, _von(statements, "nodes")


async def test_recreate_ports_nur_spalten_je_node(client, db, monkeypatch, statements):
    """Belegte Ports kommen aus (node_id, port_mappings) — nur Server desselben Nodes zählen."""
    import json

    from app.api import containers as containers_api

    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    local = await nodes_service.ensure_local_node(db)
    anderer = Node(region_id=local.region_id, name="anderer", wg_ip="10.77.7.2", status=NODE_STATUS_ONLINE)
    db.add(anderer)
    await db.commit()
    server = Server(org_id=org.id, name="s", template_name="factorio", container_id="alt",
                    status="running", cpu_limit=1, ram_limit_mb=1024, node_id=local.id)
    nachbar = Server(org_id=org.id, name="n", template_name="factorio", status="stopped",
                     node_id=local.id, port_mappings=json.dumps({"34197/udp": 34197}))
    fern = Server(org_id=org.id, name="f", template_name="factorio", status="stopped",
                  node_id=anderer.id, port_mappings=json.dumps({"34197/udp": 25565}))
    db.add_all([server, nachbar, fern])
    await db.commit()

    async def template(_db, _slug, _org):
        return {"slug": "factorio", "image": "img", "routing": "udp", "environment": {}, "volumes": [],
                "ports": [{"container": 34197, "protocol": "udp"}]}

    monkeypatch.setattr(containers_api, "get_effective_template", template)
    monkeypatch.setattr(containers_api, "ensure_image", lambda image, *, base_url=None: None)
    monkeypatch.setattr(containers_api, "get_container_volume_mounts", lambda cid, *, base_url=None: {})
    monkeypatch.setattr(containers_api, "stop_container", lambda cid, *, base_url=None, timeout=30: True)
    monkeypatch.setattr(containers_api, "remove_container", lambda cid, *, base_url=None: True)
    monkeypatch.setattr(containers_api, "create_container", lambda cfg, *, base_url=None: "neu")
    monkeypatch.setattr(containers_api, "start_container", lambda cid, *, base_url=None: True)
    statements.clear()

    resp = await client.post(f"/api/orgs/{org.id}/servers/{server.id}/recreate", headers=session_headers(chef))
    assert resp.status_code == 200, resp.text
    await db.refresh(server)
    # 34197 belegt der Nachbar auf demselben Node; 25565/udp auf dem anderen Node stört nicht
    assert json.loads(server.port_mappings) == {"34197/udp": 25565}
    ports = [s for s in statements if "port_mappings" in s and "from servers" in s and "where" not in s]
    assert len(ports) == 1 and "servers.name" not in ports[0], ports
