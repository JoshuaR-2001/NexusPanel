"""Backups melden sich live (`backup.updated` am Server-Topic) — erst nach dem Commit.

Die Backup-Liste lädt auf die Meldung hin per REST nach; der Test schaut darum
beim Melden über eine eigene Verbindung, was committet ist.
"""

import asyncio

import pytest
from sqlalchemy import text

from app.api import backups as backups_api
from app.core.config import settings
from app.models.backup import Backup
from app.models.base import get_sync_engine
from app.services import events

from tests.conftest import add_member, make_org, make_server, make_user, session_headers


@pytest.fixture
def gemeldet(monkeypatch):
    """Je `backup.updated`: (Topic, Status aller committeten Backups des Servers)."""
    out = []

    def publish(topic, event_type, data):
        if event_type != "backup.updated":
            return
        with get_sync_engine().connect() as conn:
            rows = conn.execute(
                text("SELECT status FROM backups WHERE server_id = :id ORDER BY id"), {"id": data["server_id"]}
            ).scalars().all()
        out.append((topic, list(rows)))

    monkeypatch.setattr(events, "publish", publish)
    return out


async def _setup(db):
    org = await make_org(db, "be")
    owner = await make_user(db, "be-owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "be")
    return org.id, server.id, owner


async def test_create_reports_running_then_completed(client, db, gemeldet, monkeypatch, tmp_path):
    oid, sid, owner = await _setup(db)
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    monkeypatch.setattr(
        backups_api, "_create_backup_sync", lambda *a, **kw: {"success": True, "size_bytes": 1}
    )

    resp = await client.post(f"/api/orgs/{oid}/servers/{sid}/backups", headers=session_headers(owner))
    assert resp.status_code == 200, resp.text
    for _ in range(100):  # Hintergrund-Task abwarten
        if len(gemeldet) == 2:
            break
        await asyncio.sleep(0.02)

    assert gemeldet == [(f"server:{sid}", ["running"]), (f"server:{sid}", ["completed"])]


async def test_delete_reports_after_commit(client, db, gemeldet, tmp_path):
    oid, sid, owner = await _setup(db)
    backup = Backup(server_id=sid, org_id=oid, filename="x.tar", file_path=str(tmp_path / "x.tar"), status="completed")
    db.add(backup)
    await db.commit()

    resp = await client.delete(
        f"/api/orgs/{oid}/servers/{sid}/backups/{backup.id}", headers=session_headers(owner)
    )
    assert resp.status_code == 200, resp.text
    assert gemeldet == [(f"server:{sid}", [])]


async def test_scheduled_backup_reports_after_commit(db, gemeldet, monkeypatch, tmp_path):
    from app.api import schedules as schedules_api
    from app.models.schedule import Schedule
    from app.services import nodes as nodes_service

    oid, sid, _ = await _setup(db)
    await nodes_service.ensure_local_node(db)
    plan = Schedule(server_id=sid, org_id=oid, name="nachts", action="backup",
                    cron_expression="0 3 * * *", is_active=True)
    db.add(plan)
    await db.commit()
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    monkeypatch.setattr(
        backups_api, "_create_backup_sync", lambda *a, **kw: {"success": True, "size_bytes": 1}
    )

    await schedules_api._execute_schedule(plan.id)

    assert gemeldet == [(f"server:{sid}", ["completed"])]
