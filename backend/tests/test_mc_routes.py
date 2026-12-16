"""Weiterleitungen im mc-router des Masters für Server auf Slaves."""

import httpx
import pytest

from app.core.config import settings
from app.models.node import NODE_STATUS_DISABLED, NODE_STATUS_ONLINE, Node, Region
from app.models.server import Server
from app.services import mc_routes
from app.services import nodes as nodes_service

from tests.conftest import make_org


class FakeRouter:
    def __init__(self):
        self.routes = {"lokal.example.test": {"backend": "172.19.0.5:25565"}}
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        import json
        self.calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=self.routes)
        if request.method == "POST":
            body = json.loads(request.content)
            self.routes[body["serverAddress"]] = {"backend": body["backend"]}
            return httpx.Response(201)
        if request.method == "DELETE":
            self.routes.pop(request.url.path.rsplit("/", 1)[-1], None)
            return httpx.Response(200)
        return httpx.Response(405)


@pytest.fixture
def router(monkeypatch):
    fake = FakeRouter()
    echt = httpx.AsyncClient

    def client(**kw):
        return echt(transport=httpx.MockTransport(fake.handler), **kw)

    monkeypatch.setattr(mc_routes.httpx, "AsyncClient", client)
    monkeypatch.setattr(settings, "mc_router_api_url", "http://mc-router:25564")
    mc_routes._managed.clear()

    async def template(db, name, org_id):
        return {"routing": "udp" if name == "valheim" else "tcp"}

    monkeypatch.setattr(mc_routes, "get_effective_template", template)
    monkeypatch.setattr(mc_routes, "local_container_endpoints", lambda: {})  # kein echter Docker im Test
    yield fake
    mc_routes._managed.clear()


async def _welt(db):
    org = await make_org(db, "alpha")
    local = await nodes_service.ensure_local_node(db)
    region = Region(slug="nbg", name="NBG")
    db.add(region)
    await db.flush()
    slave = Node(region_id=region.id, name="nbg-1", wg_ip="10.77.0.2", status=NODE_STATUS_ONLINE, public_host="nbg1.example.test")
    db.add(slave)
    await db.flush()

    def srv(name, node, tpl="minecraft_java", domain=True):
        s = Server(org_id=org.id, name=name, template_name=tpl, node_id=node, status="running",
                   container_id=f"c-{name}", domain=f"{name}.example.test" if domain else None)
        db.add(s)
        return s

    srv("lokal", local.id)
    remote = srv("fern", slave.id)
    srv("valheim", slave.id, tpl="valheim")       # nicht per Hostname geroutet
    srv("ohne", slave.id, domain=False)
    await db.commit()
    return remote.id, slave.id, local.id


async def test_routes_added_for_remote_tcp_servers_only(db, router):
    await _welt(db)
    assert await mc_routes.sync_routes() == 1
    assert router.routes["fern.example.test"] == {"backend": "nbg1.example.test:25565"}
    assert set(router.routes) == {"lokal.example.test", "fern.example.test"}   # lokal unangetastet
    assert await mc_routes.sync_routes() == 0                                    # idempotent
    assert [c for c in router.calls if c[0] == "POST"] == [("POST", "/routes")]


async def test_route_restored_after_router_restart(db, router):
    await _welt(db)
    await mc_routes.sync_routes()
    router.routes.pop("fern.example.test")        # mc-router neu gestartet: Speicher leer
    assert await mc_routes.sync_routes() == 1
    assert "fern.example.test" in router.routes


async def test_route_removed_when_server_leaves_slave(db, router):
    server_id, slave_id, local_id = await _welt(db)
    await mc_routes.sync_routes()
    server = await db.get(Server, server_id)
    server.node_id = local_id                     # zurück auf den Master umgezogen
    await db.commit()
    # mc-router hat die Adresse inzwischen selbst (aus den Docker-Labels) übernommen
    router.routes["fern.example.test"] = {"backend": "172.19.0.9:25565"}
    await mc_routes.sync_routes()
    assert router.routes["fern.example.test"] == {"backend": "172.19.0.9:25565"}   # nicht gelöscht
    assert mc_routes._managed == {}


async def test_route_deleted_for_deleted_server_and_disabled_node(db, router):
    server_id, slave_id, _ = await _welt(db)
    await mc_routes.sync_routes()
    node = await db.get(Node, slave_id)
    node.status = NODE_STATUS_DISABLED
    await db.commit()
    assert await mc_routes.sync_routes() == 1
    assert "fern.example.test" not in router.routes and "lokal.example.test" in router.routes


async def test_router_unreachable_is_not_fatal(db, monkeypatch):
    await _welt(db)
    mc_routes._managed.clear()

    async def template(db_, name, org_id):
        return {"routing": "tcp"}

    monkeypatch.setattr(mc_routes, "get_effective_template", template)
    monkeypatch.setattr(settings, "mc_router_api_url", "http://127.0.0.1:1")
    assert await mc_routes.sync_routes() == 0


async def test_local_server_unknown_to_router_gets_fallback_route(db, router, monkeypatch):
    """mc-router hat seine Docker-Überwachung verloren: ein laufender lokaler Server fehlt."""
    await _welt(db)
    monkeypatch.setattr(mc_routes, "local_container_endpoints", lambda: {"abc": ("nexus-s9-neu", {"172.19.0.7"})})
    org_id = (await db.execute(Server.__table__.select())).first().org_id
    local = await nodes_service.get_local_node(db)
    db.add(Server(org_id=org_id, name="neu", template_name="minecraft_java", node_id=local.id, status="running",
                  container_id="abc", domain="Neu.example.test"))
    db.add(Server(org_id=org_id, name="aus", template_name="minecraft_java", node_id=local.id, status="stopped",
                  container_id="def", domain="aus.example.test"))
    await db.commit()

    await mc_routes.sync_routes()
    assert router.routes["neu.example.test"] == {"backend": "nexus-s9-neu:25565"}
    assert "aus.example.test" not in router.routes                        # gestoppte Server nicht
    assert router.routes["lokal.example.test"] == {"backend": "172.19.0.5:25565"}   # bekannte bleiben
    posts = len([c for c in router.calls if c[0] == "POST"])
    await mc_routes.sync_routes()
    assert len([c for c in router.calls if c[0] == "POST"]) == posts      # kein erneutes Eintragen
