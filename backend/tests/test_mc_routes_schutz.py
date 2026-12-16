"""mc-router-API: Schlüssel mitschicken, überschriebene lokale Routen reparieren.

Angriff: ein Spiel-Container im selben Docker-Netz ruft POST /routes am
mc-router auf und leitet die Adresse eines fremden Servers auf sich um (oder
löscht sie). Der Abgleich des Panels muss das erkennen und zurücksetzen; die API
selbst verlangt dafür künftig einen Schlüssel.
"""

import json

import httpx
import pytest

from app.core.config import settings
from app.models.server import Server
from app.services import mc_routes
from app.services import nodes as nodes_service

from tests.conftest import make_org


class FakeRouter:
    def __init__(self):
        self.routes = {}
        self.headers = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.headers.append(request.headers.get("x-api-key"))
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
    monkeypatch.setattr(mc_routes.httpx, "AsyncClient", lambda **kw: echt(transport=httpx.MockTransport(fake.handler), **kw))
    monkeypatch.setattr(settings, "mc_router_api_url", "http://mc-router:25564")
    monkeypatch.setattr(settings, "mc_router_api_key", "geheim")
    mc_routes._managed.clear()

    async def template(db, name, org_id):
        return {"routing": "tcp", "default_port": 25565}

    monkeypatch.setattr(mc_routes, "get_effective_template", template)
    # Ein lokaler Container „abc…“ heißt nexus-s2-haupt und hat die IP 172.19.0.5
    monkeypatch.setattr(
        mc_routes, "local_container_endpoints",
        lambda: {"abc123def456" + "0" * 52: ("nexus-s2-haupt", {"172.19.0.5"})},
    )
    yield fake
    mc_routes._managed.clear()


async def _lokaler_server(db):
    org = await make_org(db, "alpha")
    local = await nodes_service.ensure_local_node(db)
    db.add(Server(org_id=org.id, name="haupt", template_name="minecraft_java", node_id=local.id, status="running",
                  container_id="abc123def456" + "0" * 52, domain="s2.example.test"))
    await db.commit()


async def test_api_key_wird_mitgeschickt(db, router):
    await _lokaler_server(db)
    await mc_routes.sync_routes()
    assert router.headers and set(router.headers) == {"geheim"}


async def test_eigene_route_des_routers_bleibt_unangetastet(db, router):
    await _lokaler_server(db)
    router.routes["s2.example.test"] = {"backend": "172.19.0.5:25565"}  # vom mc-router aus den Labels gebildet
    assert await mc_routes.sync_routes() == 0
    assert router.routes["s2.example.test"] == {"backend": "172.19.0.5:25565"}


async def test_umgeleitete_route_wird_repariert(db, router):
    await _lokaler_server(db)
    router.routes["s2.example.test"] = {"backend": "172.19.0.66:25565"}  # Angreifer-Container
    assert await mc_routes.sync_routes() == 1
    assert router.routes["s2.example.test"] == {"backend": "nexus-s2-haupt:25565"}


async def test_geloeschte_route_wird_neu_eingetragen(db, router):
    await _lokaler_server(db)
    assert await mc_routes.sync_routes() == 1
    assert router.routes["s2.example.test"] == {"backend": "nexus-s2-haupt:25565"}
