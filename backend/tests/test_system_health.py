"""Punkt 4: Admin-Systemübersicht mit einer Listenabfrage.

Vorher fragte `containers.list(all=True)` jeden Container einzeln ab (inspect)
und `c.image` jedes Image dazu — bei 49 Containern rund 2,5 s. Jetzt genügen
eine Container- und eine Image-Liste; die Felder bleiben dieselben.
"""

from app.api import system_health
from tests.conftest import make_user, session_headers


class _Api:
    def __init__(self, aufrufe):
        self.aufrufe = aufrufe

    def containers(self, all=False):
        self.aufrufe.append("containers")
        return [
            {"Id": "a" * 64, "Names": ["/mc-eins"], "ImageID": "sha256:" + "1" * 64, "State": "running"},
            {"Id": "b" * 64, "Names": ["/alt"], "ImageID": "sha256:" + "2" * 64, "State": "exited"},
        ]

    def images(self):
        self.aufrufe.append("images")
        return [
            {"Id": "sha256:" + "1" * 64, "RepoTags": ["itzg/minecraft-server:latest", "itzg/mc:x"]},
            {"Id": "sha256:" + "2" * 64, "RepoTags": ["<none>:<none>"]},
        ]


class _Client:
    def __init__(self, aufrufe):
        self.aufrufe = aufrufe
        self.api = _Api(aufrufe)

    def info(self):
        self.aufrufe.append("info")
        return {"ServerVersion": "27.0", "Containers": 2, "ContainersRunning": 1, "ContainersStopped": 1}

    @property
    def containers(self):
        raise AssertionError("containers.list fragt jeden Container einzeln ab")

    @property
    def images(self):
        raise AssertionError("Images einzeln abgefragt")

    def close(self):
        pass


def test_docker_info_drei_abfragen_gleiche_felder(monkeypatch):
    aufrufe: list[str] = []
    monkeypatch.setattr(system_health, "get_docker_client", lambda *a, **k: _Client(aufrufe))

    info = system_health._get_docker_info()

    assert sorted(aufrufe) == ["containers", "images", "info"]
    assert info["status"] == "ok"
    assert info["containers"] == [
        {"id": "a" * 12, "name": "mc-eins", "image": "itzg/minecraft-server:latest",
         "status": "running", "state": "running"},
        # ohne Tag: kurze Image-ID wie docker-py `Image.short_id`
        {"id": "b" * 12, "name": "alt", "image": "sha256:" + "2" * 12,
         "status": "exited", "state": "exited"},
    ]


async def test_health_endpunkt_form(client, db, monkeypatch):
    monkeypatch.setattr(system_health, "get_docker_client", lambda *a, **k: _Client([]))
    admin = await make_user(db, "chef", global_role="super_admin")
    await db.commit()

    resp = await client.get("/api/admin/health", headers=session_headers(admin))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"status", "database", "docker", "disk"}
    assert body["docker"]["status"] == "ok"
    assert len(body["docker"]["containers"]) == 2
    # SQLite kennt VERSION() nicht -> DB-Fehler, Gesamtstatus wie bisher "degraded"
    assert body["database"]["status"] == "error"
    assert body["status"] in ("degraded", "warning")
