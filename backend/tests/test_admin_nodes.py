"""Admin-API für Regionen/Nodes, `.conf`-Erzeugung, Org-Regionen."""

import base64

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.node import NODE_STATUS_ONLINE, Node, OrgRegion, Region
from app.models.server import Server
from app.services import nodes as nodes_service
from app.services import wireguard

from tests.conftest import add_member, make_org, make_user, session_headers


@pytest.fixture
def wg(monkeypatch):
    """Nachgebildeter wg-Dienst: merkt sich die gemeldeten Peers."""
    zustand = {"peers": None, "aufrufe": []}

    async def fake_api(method, path, json=None):
        zustand["aufrufe"].append((method, path))
        if path == "/status":
            return {"public_key": "MASTERPUBKEY=", "peers": {}}
        if (method, path) == ("PUT", "/peers"):
            zustand["peers"] = json["peers"]
            return {"ok": True}
        raise AssertionError(path)

    monkeypatch.setattr(wireguard, "_api", fake_api)
    monkeypatch.setattr(settings, "wg_api_secret", "geheim")
    monkeypatch.setattr(settings, "wg_endpoint", "panel.example.test:51820")
    return zustand


@pytest.fixture
async def admin(db):
    user = await make_user(db, "chef", global_role="super_admin")
    await nodes_service.ensure_local_node(db)
    await db.commit()
    return session_headers(user)


async def _new_region(client, admin, slug="nbg"):
    resp = await client.post("/api/admin/regions", headers=admin, json={"slug": slug, "name": slug.upper()})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def test_only_super_admin(client, db):
    await nodes_service.ensure_local_node(db)
    await db.commit()
    for rolle in ("user", "super_mod"):
        kopf = session_headers(await make_user(db, f"u-{rolle}", global_role=rolle))
        assert (await client.get("/api/admin/regions", headers=kopf)).status_code == 403
        assert (await client.post("/api/admin/regions", headers=kopf, json={"slug": "x", "name": "X"})).status_code == 403
        assert (await client.post("/api/admin/nodes", headers=kopf, json={"name": "n", "region_id": 1})).status_code == 403
        assert (await client.put("/api/admin/orgs/1/regions", headers=kopf, json={"region_ids": []})).status_code == 403
    assert (await client.get("/api/admin/regions")).status_code == 401


async def test_region_lifecycle(client, admin):
    rid = await _new_region(client, admin)
    assert (await client.post("/api/admin/regions", headers=admin, json={"slug": "nbg", "name": "x"})).status_code == 409
    assert (await client.post("/api/admin/regions", headers=admin, json={"slug": "Nbg West!", "name": "x"})).status_code == 400

    liste = (await client.get("/api/admin/regions", headers=admin)).json()
    assert [r["slug"] for r in liste["regions"]] == ["standard", "nbg"]
    standard = liste["regions"][0]
    assert standard["is_default"] and standard["nodes"][0]["is_local"]
    assert liste["wireguard"]["configured"] is False

    # Standard-Region ist geschützt
    assert (await client.patch(f"/api/admin/regions/{standard['id']}", headers=admin, json={"enabled": False})).status_code == 400
    assert (await client.delete(f"/api/admin/regions/{standard['id']}", headers=admin)).status_code == 400

    resp = await client.patch(f"/api/admin/regions/{rid}", headers=admin, json={"name": "Nürnberg", "enabled": False})
    assert resp.json()["name"] == "Nürnberg" and resp.json()["enabled"] is False
    assert (await client.delete(f"/api/admin/regions/{rid}", headers=admin)).status_code == 204


async def test_node_needs_wireguard(client, admin):
    rid = await _new_region(client, admin)
    resp = await client.post("/api/admin/nodes", headers=admin, json={"name": "nbg-1", "region_id": rid})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "WG_NOT_CONFIGURED"


async def test_create_node_returns_conf_once(client, admin, db, wg):
    rid = await _new_region(client, admin)
    resp = await client.post(
        "/api/admin/nodes", headers=admin,
        json={"name": "nbg-1", "region_id": rid, "max_cpu_cores": 8, "max_ram_mb": 32768, "public_host": "nbg1.example.test"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    node = body["node"]
    assert body["filename"] == "nbg-1.conf"
    assert node["status"] == "pending" and node["wg_ip"] == "10.77.0.2" and not node["is_local"]

    conf = body["config"]
    zeilen = dict(z.split(" = ", 1) for z in conf.splitlines() if " = " in z)
    assert zeilen["# Nexus-Node-Id"] == str(node["id"])
    assert zeilen["# Nexus-Master-WG"] == "10.77.0.1"
    assert zeilen["# Nexus-Docker-Subnet"] == f"10.78.{node['id']}.0/24"
    assert zeilen["Address"] == "10.77.0.2/32"
    assert zeilen["PublicKey"] == "MASTERPUBKEY="
    assert zeilen["Endpoint"] == "panel.example.test:51820"
    assert zeilen["AllowedIPs"] == "10.77.0.1/32"       # Slave erreicht nur den Master
    assert len(base64.b64decode(zeilen["PrivateKey"])) == 32

    # Gespeichert ist nur der öffentliche Schlüssel — und der passt zum privaten.
    gespeichert = (await db.execute(select(Node).where(Node.id == node["id"]))).scalar_one()
    assert gespeichert.wg_public_key and gespeichert.wg_public_key != zeilen["PrivateKey"]
    assert wg["peers"] == [{
        "node_id": node["id"], "public_key": gespeichert.wg_public_key, "wg_ip": "10.77.0.2",
        "docker_subnet": f"10.78.{node['id']}.0/24", "docker_port": 2375,
        "forward_port": settings.wg_docker_port_base + node["id"],
    }]

    # Die Konfiguration ist später nicht mehr abrufbar
    liste = (await client.get("/api/admin/regions", headers=admin)).text
    assert zeilen["PrivateKey"] not in liste and '"config"' not in liste and "PrivateKey" not in liste

    # Doppelter Name / ungültiger Name
    assert (await client.post("/api/admin/nodes", headers=admin, json={"name": "nbg-1", "region_id": rid})).status_code == 409
    assert (await client.post("/api/admin/nodes", headers=admin, json={"name": "Böse Name", "region_id": rid})).status_code == 400
    assert (await client.post("/api/admin/nodes", headers=admin, json={"name": "nbg-2", "region_id": rid, "public_host": "a b"})).status_code == 400
    zweiter = await client.post("/api/admin/nodes", headers=admin, json={"name": "nbg-2", "region_id": rid})
    assert zweiter.json()["node"]["wg_ip"] == "10.77.0.3"


async def test_rekey_disable_delete(client, admin, db, wg):
    rid = await _new_region(client, admin)
    erst = (await client.post("/api/admin/nodes", headers=admin, json={"name": "nbg-1", "region_id": rid})).json()
    nid = erst["node"]["id"]
    alter_key = wg["peers"][0]["public_key"]

    neu = (await client.post(f"/api/admin/nodes/{nid}/rekey", headers=admin)).json()
    assert neu["config"] != erst["config"] and wg["peers"][0]["public_key"] != alter_key

    # Deaktivieren nimmt den Peer heraus (Tunnel zu), Aktivieren bringt ihn zurück
    resp = await client.patch(f"/api/admin/nodes/{nid}", headers=admin, json={"disabled": True})
    assert resp.json()["status"] == "disabled" and wg["peers"] == []
    resp = await client.patch(f"/api/admin/nodes/{nid}", headers=admin, json={"disabled": False, "max_ram_mb": 4096})
    assert resp.json()["status"] == "pending" and resp.json()["max_ram_mb"] == 4096 and len(wg["peers"]) == 1

    # Node mit Servern ist nicht löschbar, Region mit Nodes auch nicht
    org = await make_org(db, "alpha")
    db.add(Server(org_id=org.id, name="s", template_name="minecraft_java", node_id=nid, status="stopped"))
    await db.commit()
    assert (await client.delete(f"/api/admin/nodes/{nid}", headers=admin)).status_code == 409
    assert (await client.delete(f"/api/admin/regions/{rid}", headers=admin)).status_code == 409
    await db.execute(Server.__table__.delete())
    await db.commit()
    assert (await client.delete(f"/api/admin/nodes/{nid}", headers=admin)).status_code == 204
    assert wg["peers"] == []

    lokal = (await db.execute(select(Node.id).where(Node.is_local.is_(True)))).scalar_one()
    assert (await client.delete(f"/api/admin/nodes/{lokal}", headers=admin)).status_code == 400
    assert (await client.post(f"/api/admin/nodes/{lokal}/rekey", headers=admin)).status_code == 400
    assert (await client.patch(f"/api/admin/nodes/{lokal}", headers=admin, json={"disabled": True})).status_code == 400


async def test_org_regions_and_member_view(client, admin, db):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    fremd = await make_user(db, "fremd")
    rid = await _new_region(client, admin)
    standard = (await db.execute(select(Region.id).where(Region.is_default.is_(True)))).scalar_one()
    db.add(OrgRegion(org_id=org.id, region_id=standard))
    db.add(Node(region_id=rid, name="nbg-1", wg_ip="10.77.0.9", status=NODE_STATUS_ONLINE))
    await db.commit()

    resp = await client.put(f"/api/admin/orgs/{org.id}/regions", headers=admin, json={"region_ids": [standard, rid]})
    assert resp.json() == {"region_ids": sorted([standard, rid])}
    assert (await client.put(f"/api/admin/orgs/{org.id}/regions", headers=admin, json={"region_ids": [9999]})).status_code == 400
    assert (await client.put("/api/admin/orgs/9999/regions", headers=admin, json={"region_ids": []})).status_code == 404

    sicht = (await client.get(f"/api/orgs/{org.id}/regions", headers=session_headers(owner))).json()
    assert [(r["slug"], r["available"], r["is_master"]) for r in sicht] == [("standard", True, True), ("nbg", True, False)]
    assert "nodes" not in sicht[0] and "wg_ip" not in str(sicht)      # keine Interna für Orgs
    assert (await client.get(f"/api/orgs/{org.id}/regions", headers=session_headers(fremd))).status_code == 404

    # Entzug + deaktivierte Region verschwinden aus der Auswahl
    await client.put(f"/api/admin/orgs/{org.id}/regions", headers=admin, json={"region_ids": [rid]})
    await client.patch(f"/api/admin/regions/{rid}", headers=admin, json={"enabled": False})
    assert (await client.get(f"/api/orgs/{org.id}/regions", headers=session_headers(owner))).json() == []
    assert (await client.get(f"/api/admin/orgs/{org.id}/regions", headers=admin)).json() == {"region_ids": [rid]}


async def test_new_org_gets_default_region(client, admin, db):
    resp = await client.post("/api/orgs", headers=admin, json={"name": "Neu", "slug": "neu"})
    assert resp.status_code in (200, 201), resp.text
    standard = (await db.execute(select(Region.id).where(Region.is_default.is_(True)))).scalar_one()
    assert await nodes_service.allowed_region_ids(db, resp.json()["id"]) == {standard}


async def test_region_orgs_and_server_region_map(client, admin, db):
    a = await make_org(db, "alpha")
    b = await make_org(db, "beta")
    owner = await make_user(db, "owner")
    await add_member(db, owner, a)
    a_id, b_id = a.id, b.id
    rid = await _new_region(client, admin)
    lokal = (await db.execute(select(Node).where(Node.is_local.is_(True)))).scalar_one()
    standard, lokal_id = lokal.region_id, lokal.id
    remote = Node(region_id=rid, name="nbg-1", wg_ip="10.77.0.9", status=NODE_STATUS_ONLINE)
    db.add(remote)
    await db.flush()
    db.add(Server(org_id=a_id, name="hier", template_name="minecraft_java", node_id=lokal_id, status="stopped"))
    db.add(Server(org_id=a_id, name="alt", template_name="minecraft_java", node_id=None, status="stopped"))
    db.add(Server(org_id=a_id, name="dort", template_name="minecraft_java", node_id=remote.id, status="stopped"))
    await db.commit()

    resp = await client.put(f"/api/admin/regions/{rid}/orgs", headers=admin, json={"org_ids": [a_id, b_id]})
    assert resp.json() == {"org_ids": sorted([a_id, b_id])}
    assert await nodes_service.allowed_region_ids(db, b_id) == {rid}
    liste = (await client.get("/api/admin/regions", headers=admin)).json()["regions"]
    assert next(r for r in liste if r["id"] == rid)["org_ids"] == sorted([a_id, b_id])

    await client.put(f"/api/admin/regions/{rid}/orgs", headers=admin, json={"org_ids": [a_id]})
    assert await nodes_service.allowed_region_ids(db, b_id) == set()
    assert (await client.put(f"/api/admin/regions/{rid}/orgs", headers=admin, json={"org_ids": [9999]})).status_code == 400
    assert (await client.put("/api/admin/regions/9999/orgs", headers=admin, json={"org_ids": []})).status_code == 404
    kopf = session_headers(owner)
    assert (await client.put(f"/api/admin/regions/{rid}/orgs", headers=kopf, json={"org_ids": []})).status_code == 403

    karte = (await client.get(f"/api/orgs/{a_id}/regions/servers", headers=kopf)).json()
    namen = sorted(v["region_name"] for v in karte.values())
    assert namen == ["NBG", "Standard", "Standard"] and "node" not in str(karte).lower()
    assert {v["region_id"] for v in karte.values()} == {standard, rid}
    assert (await client.get(f"/api/orgs/{b_id}/regions/servers", headers=kopf)).status_code == 404
