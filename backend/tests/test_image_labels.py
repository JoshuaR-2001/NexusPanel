"""Image-LABELs dürfen keine Traefik-/mc-router-Routen einschleusen.

Docker vererbt die LABELs eines Images an den Container. Ein frei wählbares
Image mit ``traefik.http.routers.x.rule=Host(`<Panel-Domain>`)`` bekäme so den
Panel-Verkehr (Logins, Cookies) — oder per ``mc-router.host`` die Minecraft-
Adresse eines fremden Servers.
"""

import pytest
from sqlalchemy import select

from app.api import containers as containers_api
from app.models.server import Server
from app.services import docker as docker_service
from app.services import nodes as nodes_service

from tests.conftest import make_org, make_user, session_headers


class _Image:
    def __init__(self, labels):
        self.attrs = {"Config": {"Labels": labels}}


class _Client:
    def __init__(self, labels):
        self._image = _Image(labels)
        self.images = self

    def get(self, image):
        return self._image

    def pull(self, image):
        raise AssertionError("Image liegt lokal, kein Pull")

    def close(self):
        pass


@pytest.fixture
def image_labels(monkeypatch):
    halter = {}
    monkeypatch.setattr(docker_service, "_make_client", lambda base_url: _Client(halter.get("labels") or {}))
    return halter


def test_image_mit_traefik_label_wird_abgelehnt(image_labels):
    image_labels["labels"] = {
        "traefik.enable": "true",
        "traefik.http.routers.evil.rule": "Host(`panel.example.com`)",
        "traefik.http.routers.evil.priority": "1000",
        "org.opencontainers.image.title": "harmlos",
    }
    with pytest.raises(docker_service.ImageLabelsRejected) as exc:
        docker_service.ensure_image("boese/image:latest")
    assert "traefik.http.routers.evil.rule" in str(exc.value)
    assert "org.opencontainers" not in str(exc.value)


def test_image_mit_mc_router_label_wird_abgelehnt(image_labels):
    image_labels["labels"] = {"MC-Router.host": "s2.example.com", "mc-router.default": "true"}
    with pytest.raises(docker_service.ImageLabelsRejected):
        docker_service.ensure_image("boese/image:latest")


def test_image_ohne_routing_labels_ist_erlaubt(image_labels):
    image_labels["labels"] = {"manymine.enable": "true", "org.opencontainers.image.title": "mc"}
    docker_service.ensure_image("itzg/minecraft-server:latest")
    image_labels["labels"] = None  # Image ganz ohne LABELs (Config.Labels = null)
    docker_service.ensure_image("nexus/space-engineers-ng:1.0")


async def test_create_server_lehnt_image_mit_routing_labels_ab(client, db, image_labels):
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    await db.commit()
    image_labels["labels"] = {"traefik.http.routers.evil.rule": "Host(`panel.example.com`)"}

    resp = await client.post(
        f"/api/orgs/{org.id}/servers", headers=session_headers(chef),
        json={"name": "mc", "template_name": "minecraft_java", "cpu_limit": 1, "ram_limit_mb": 1024},
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "IMAGE_LABELS_REJECTED", resp.text
    assert (await db.execute(select(Server))).scalars().all() == []


def test_create_container_prueft_auch_ohne_vorherige_pruefung(image_labels, monkeypatch):
    """Zweite Verteidigungslinie: create_container selbst ruft ensure_image auf."""
    image_labels["labels"] = {"mc-router.host": "fremd.example.com"}
    with pytest.raises(docker_service.ImageLabelsRejected):
        docker_service.create_container({"image": "boese/image:latest", "labels": {}})
    assert containers_api.ImageLabelsRejected is docker_service.ImageLabelsRejected
