"""„Neu erstellen“ stoppt den Container sauber, bevor er entfernt wird."""

from app.api import containers as containers_api
from app.models.server import Server
from app.services import nodes as nodes_service

from tests.conftest import make_org, make_user, session_headers

TEMPLATE = {
    "slug": "minecraft_java", "image": "img", "routing": "tcp", "default_port": 25565,
    "ports": [{"container": 25565, "protocol": "tcp"}], "environment": {}, "volumes": [],
}


async def test_recreate_stops_before_remove(client, db, monkeypatch):
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", container_id="alt",
                    status="running", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()

    ablauf = []

    async def template(_db, _slug, _org):
        return TEMPLATE

    monkeypatch.setattr(containers_api, "get_effective_template", template)
    monkeypatch.setattr(containers_api, "ensure_image", lambda image, *, base_url=None: ablauf.append(("image", image)))
    monkeypatch.setattr(containers_api, "get_container_volume_mounts", lambda cid, *, base_url=None: {})
    monkeypatch.setattr(containers_api, "stop_container", lambda cid, *, base_url=None, timeout=30: ablauf.append(("stop", cid)) or True)
    monkeypatch.setattr(containers_api, "remove_container", lambda cid, *, base_url=None: ablauf.append(("remove", cid)) or True)
    monkeypatch.setattr(containers_api, "create_container", lambda cfg, *, base_url=None: ablauf.append(("create", "neu")) or "neu")
    monkeypatch.setattr(containers_api, "start_container", lambda cid, *, base_url=None: ablauf.append(("start", cid)) or True)

    resp = await client.post(f"/api/orgs/{org.id}/servers/{server.id}/recreate", headers=session_headers(chef))
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "running"
    # remove(force) wäre ein SIGKILL ohne Speichern — der Stopp muss davor liegen.
    assert ablauf == [("image", "img"), ("stop", "alt"), ("remove", "alt"), ("create", "neu"), ("start", "neu")]


async def test_recreate_keeps_old_container_when_image_is_missing(client, db, monkeypatch):
    """Lokal gebautes Image fehlt auf dem Node: verständlicher Fehler, alter Container bleibt."""
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", container_id="alt",
                    status="running", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()
    entfernt = []

    async def template(_db, _slug, _org):
        return TEMPLATE

    def fehlt(image, *, base_url=None):
        raise containers_api.ImageUnavailable(image)

    monkeypatch.setattr(containers_api, "get_effective_template", template)
    monkeypatch.setattr(containers_api, "ensure_image", fehlt)
    monkeypatch.setattr(containers_api, "stop_container", lambda cid, *, base_url=None, timeout=30: entfernt.append(cid) or True)
    monkeypatch.setattr(containers_api, "remove_container", lambda cid, *, base_url=None: entfernt.append(cid) or True)

    resp = await client.post(f"/api/orgs/{org.id}/servers/{server.id}/recreate", headers=session_headers(chef))
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "IMAGE_UNAVAILABLE", resp.text
    assert "install.sh images" in resp.json()["error"]["message"]
    assert entfernt == []


async def test_create_reports_missing_image_and_leaves_no_server(client, db, monkeypatch):
    from sqlalchemy import select

    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    await db.commit()

    def fehlt(image, *, base_url=None):
        raise containers_api.ImageUnavailable(image)

    monkeypatch.setattr(containers_api, "ensure_image", fehlt)
    resp = await client.post(
        f"/api/orgs/{org.id}/servers", headers=session_headers(chef),
        json={"name": "se", "template_name": "space_engineers", "cpu_limit": 1, "ram_limit_mb": 1024},
    )
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "IMAGE_UNAVAILABLE", resp.text
    assert (await db.execute(select(Server))).scalars().all() == []


async def test_delete_marks_volumes_and_removes_backup_files(client, db, monkeypatch, tmp_path):
    from sqlalchemy import select

    from app.models.backup import Backup
    from app.models.node import MigrationLeftover

    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", container_id="alt",
                    status="stopped", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()
    archiv = tmp_path / "b.tar"
    archiv.write_bytes(b"x")
    db.add(Backup(server_id=server.id, org_id=org.id, filename="b.tar", file_path=str(archiv), status="completed"))
    await db.commit()
    sid = server.id

    monkeypatch.setattr(containers_api, "get_container_volume_mounts",
                        lambda cid, *, base_url=None: {"/data": f"nexus-s{sid}-s-data", "/fremd": "geteiltes-volume"})
    monkeypatch.setattr(containers_api, "remove_container", lambda cid, *, base_url=None: True)

    resp = await client.delete(f"/api/orgs/{org.id}/servers/{sid}", headers=session_headers(chef))
    assert resp.status_code == 204, resp.text
    reste = (await db.execute(select(MigrationLeftover.volume_name))).scalars().all()
    assert reste == [f"nexus-s{sid}-s-data"]  # fremde Volumes nie
    assert not archiv.exists()


async def test_delete_refuses_when_container_survives(client, db, monkeypatch):
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", container_id="alt",
                    status="running", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()
    monkeypatch.setattr(containers_api, "get_container_volume_mounts", lambda cid, *, base_url=None: {})
    monkeypatch.setattr(containers_api, "remove_container", lambda cid, *, base_url=None: False)
    monkeypatch.setattr(containers_api, "get_container_status", lambda cid, *, base_url=None: "running")

    resp = await client.delete(f"/api/orgs/{org.id}/servers/{server.id}", headers=session_headers(chef))
    assert resp.status_code == 502 and resp.json()["error"]["code"] == "DELETE_FAILED"
    assert await db.get(Server, server.id) is not None


async def test_failed_scheduled_backup_is_marked_failed(db, monkeypatch, tmp_path):
    """Wirft die Backup-Erstellung, darf der Eintrag nicht für immer „running“ bleiben."""
    from sqlalchemy import select

    from app.api import backups as backups_api
    from app.api import schedules as schedules_api
    from app.core.config import settings
    from app.core.errors import AppError
    from app.models.backup import Backup
    from app.models.schedule import Schedule

    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", container_id="c1",
                    status="running", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()
    plan = Schedule(server_id=server.id, org_id=org.id, name="nachts", action="backup",
                    cron_expression="0 3 * * *", is_active=True)
    db.add(plan)
    await db.commit()
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))

    def kaputt(container_id, backup_path, filename, base_url=None, paths=None, **kw):
        (tmp_path / filename).write_bytes(b"halb")
        raise AppError("BACKUP_ERROR", "Platte voll", 500)

    monkeypatch.setattr(backups_api, "_create_backup_sync", kaputt)
    plan_id = plan.id
    await schedules_api._execute_schedule(plan_id)

    db.expire_all()
    eintrag = (await db.execute(select(Backup))).scalars().one()
    assert eintrag.status == "failed" and "Platte voll" in (eintrag.error_message or "")
    assert list(tmp_path.iterdir()) == []
    assert (await db.get(Schedule, plan_id)).last_status == "failed"
