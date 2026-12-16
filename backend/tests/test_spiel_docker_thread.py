"""Punkt 9: Docker-Aufrufe der Spiel-Tabs laufen nie im Event-Loop.

Space Engineers, Factorio und Palworld holten Client + Container und lasen/
schrieben ihre Konfig direkt im Loop — bei einem hängenden entfernten Node
stand das ganze Backend bis zu 30 s. Der Test ersetzt den Docker-Client durch
einen Stellvertreter, der bei jedem Docker-Aufruf festhält, ob er im Loop lief.
"""

import asyncio

import pytest
from docker.errors import NotFound

from app.api import factorio, palworld, space_engineers
from tests.conftest import add_member, make_org, make_server, make_user, session_headers


def _im_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


@pytest.fixture
def docker_aufrufe(monkeypatch):
    aufrufe: list[tuple[str, bool]] = []

    class Container:
        attrs: dict = {}

        def get_archive(self, path):
            aufrufe.append(("get_archive", _im_loop()))
            raise NotFound("fehlt")

        def put_archive(self, parent, data):
            aufrufe.append(("put_archive", _im_loop()))
            return True

    class Containers:
        def get(self, container_id):
            aufrufe.append(("containers.get", _im_loop()))
            return Container()

    class Client:
        containers = Containers()

        def close(self):
            pass

    for modul in (factorio, palworld, space_engineers):
        monkeypatch.setattr(modul, "get_docker_client", lambda *a, **k: Client())
    return aufrufe


def nur_im_thread(aufrufe, erwartet: set[str]) -> None:
    assert {name for name, _ in aufrufe} == erwartet, aufrufe
    assert not any(im_loop for _, im_loop in aufrufe), aufrufe
    aufrufe.clear()


async def _server(db, template: str):
    user = await make_user(db, "spieler")
    org = await make_org(db, "Spielorg")
    await add_member(db, user, org)
    server = await make_server(db, org, "spiel")
    server.template_name = template
    await db.commit()
    return session_headers(user), f"/api/orgs/{org.id}/servers/{server.id}"


async def test_factorio_im_thread(client, db, docker_aufrufe):
    headers, basis = await _server(db, "factorio")
    url = f"{basis}/factorio-settings"

    resp = await client.get(url, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["exists"] is False
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive"})

    resp = await client.put(url, headers=headers, json={"values": {}})
    assert resp.status_code == 200, resp.text
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive", "put_archive"})


async def test_palworld_im_thread(client, db, docker_aufrufe):
    headers, basis = await _server(db, "palworld")
    url = f"{basis}/palworld-settings"

    resp = await client.get(url, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["exists"] is False
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive"})

    resp = await client.put(url, headers=headers, json={"values": {}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["compile_script_patched"] is True
    nur_im_thread(docker_aufrufe, {"containers.get", "put_archive"})


async def test_space_engineers_im_thread(client, db, docker_aufrufe):
    headers, basis = await _server(db, "space_engineers")

    resp = await client.get(f"{basis}/se/settings", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["exists"] is False
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive"})

    # Config fehlt (Erstboot) → gleiche 409 wie bisher, Abruf trotzdem im Thread.
    resp = await client.get(f"{basis}/se/mods", headers=headers)
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "CONFIG_NOT_FOUND"
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive"})

    # Kollektionsliste lesen (vorher direkt im Loop).
    resp = await client.delete(f"{basis}/se/collections/123", headers=headers)
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "COLLECTION_NOT_FOUND"
    nur_im_thread(docker_aufrufe, {"containers.get", "get_archive"})
