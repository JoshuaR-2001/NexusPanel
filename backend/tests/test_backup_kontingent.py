"""Backups füllen die Platte: Das Kontingent griff erst nach dem Schreiben.
Eine Sparse-Datei im Volume (z. B. 200 GB, belegt nichts) wurde komplett ins
Backup gestreamt, bevor enforce_backup_quota es wieder löschte.
"""

import io
import tarfile

import pytest

from app.api import backups as backups_api
from app.core.config import settings
from app.core.errors import AppError
from app.models.backup import Backup
from app.models.organization import Organization
from app.services.backup_quota import GB, remaining_backup_bytes

from tests.conftest import add_member, make_org, make_server, make_user, session_headers


def _tar_mit_riesendatei(mb: int) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo("data/welt.bin")
        info.size = mb * 1024 * 1024
        tar.addfile(info, io.BytesIO(b"\0" * info.size))  # wie eine Sparse-Datei: Nullen, aber lang
    return buf.getvalue()


class Container:
    attrs = {"Mounts": [{"Type": "volume", "Destination": "/data"}]}

    def __init__(self, blob: bytes):
        self.blob, self.geliefert = blob, 0

    def get_archive(self, path):
        def chunks():
            for i in range(0, len(self.blob), 256 * 1024):
                self.geliefert += min(256 * 1024, len(self.blob) - i)
                yield self.blob[i : i + 256 * 1024]
        return chunks(), {}


def _client(monkeypatch, container):
    class Client:
        class containers:
            @staticmethod
            def get(_cid):
                return container

        def close(self):
            pass

    monkeypatch.setattr(backups_api, "get_docker_client", lambda base_url=None: Client())


def test_schreiben_bricht_beim_kontingent_ab_und_raeumt_auf(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    container = Container(_tar_mit_riesendatei(64))
    _client(monkeypatch, container)
    with pytest.raises(AppError) as exc:
        backups_api._create_backup_sync("c", str(tmp_path), "b.tar", None, None, max_bytes=4 * 1024 * 1024)
    assert exc.value.code == "BACKUP_QUOTA_EXCEEDED" and exc.value.status_code == 413
    assert list(tmp_path.iterdir()) == []                 # keine Teildatei
    assert container.geliefert < 8 * 1024 * 1024          # Stream früh abgebrochen, nicht 64 MiB gelesen


def test_ohne_deckel_und_innerhalb_des_kontingents_wie_bisher(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    _client(monkeypatch, Container(_tar_mit_riesendatei(1)))
    assert backups_api._create_backup_sync("c", str(tmp_path), "a.tar", None, None)["success"]
    assert backups_api._create_backup_sync("c", str(tmp_path), "b.tar", None, None, max_bytes=4 * 1024 * 1024)["success"]


async def test_freies_kontingent_wird_vorab_berechnet(db):
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1")
    assert await remaining_backup_bytes(db, server) == 20 * GB  # Org-Standard 20 GB, nichts belegt
    org.max_backup_gb_per_container = 0
    await db.commit()
    assert await remaining_backup_bytes(db, server) is None  # 0 = unbegrenzt
    org.max_backup_gb_per_container = 2
    db.add(Backup(server_id=server.id, org_id=org.id, filename="x", file_path="/x", status="completed", size_bytes=int(1.5 * GB)))
    db.add(Backup(server_id=server.id, org_id=org.id, filename="y", file_path="/y", status="failed", size_bytes=5 * GB))
    await db.commit()
    assert await remaining_backup_bytes(db, server) == int(0.5 * GB)


async def test_aufgebrauchtes_kontingent_startet_kein_backup(client, db, monkeypatch, tmp_path):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "s1")
    org.max_backup_gb_per_container = 1
    db.add(Backup(server_id=server.id, org_id=org.id, filename="x", file_path="/x", status="completed", size_bytes=GB))
    await db.commit()
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    gestartet = []
    monkeypatch.setattr(backups_api, "_create_backup_sync", lambda *a, **kw: gestartet.append(a) or {"success": True, "size_bytes": 1})

    resp = await client.post(f"/api/orgs/{org.id}/servers/{server.id}/backups", headers=session_headers(owner))
    assert resp.status_code == 413 and resp.json()["error"]["code"] == "BACKUP_QUOTA_EXCEEDED", resp.text
    assert gestartet == []
