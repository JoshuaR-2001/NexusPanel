"""Server-Ereignisse gehen erst nach dem Commit raus.

Wer auf ein Ereignis hin per REST nachlädt, liest über eine andere Verbindung —
der Test schaut beim Melden genauso von außen in die DB.
"""

import pytest
from sqlalchemy import select, text

from app.models.base import get_sync_engine
from app.models.node import OrgRegion, Region
from app.models.server import Server
from app.services import events
from app.services import nodes as nodes_service

from tests.conftest import add_member, make_org, make_server, make_user, session_headers


@pytest.fixture
def gemeldet(monkeypatch):
    """Je Ereignis: (Topic, Typ, Name/Org des Servers laut committeter DB oder None)."""
    out = []

    def publish(topic, event_type, data):
        if not event_type.startswith("server."):
            return  # z. B. notification.created beim Übertragen
        with get_sync_engine().connect() as conn:
            row = conn.execute(
                text("SELECT name, org_id FROM servers WHERE id = :id"), {"id": data["server_id"]}
            ).first()
        out.append((topic, event_type, tuple(row) if row else None))

    monkeypatch.setattr(events, "publish", publish)
    return out


async def _setup(db, **kw):
    org = await make_org(db, "pc")
    owner = await make_user(db, "pc-owner")
    await add_member(db, owner, org)
    server = await make_server(db, org, "alt", **kw)
    return org.id, server.id, owner


async def test_update_reports_after_commit(client, db, gemeldet):
    oid, sid, owner = await _setup(db)
    resp = await client.put(f"/api/orgs/{oid}/servers/{sid}", headers=session_headers(owner), json={"name": "neu"})
    assert resp.status_code == 200, resp.text
    assert gemeldet == [
        (f"server:{sid}", "server.updated", ("neu", oid)),
        (f"org:{oid}", "server.updated", ("neu", oid)),
    ]


async def test_delete_reports_after_commit(client, db, gemeldet):
    oid, sid, owner = await _setup(db, container_id=None)
    resp = await client.delete(f"/api/orgs/{oid}/servers/{sid}", headers=session_headers(owner))
    assert resp.status_code == 204, resp.text
    assert gemeldet == [(f"server:{sid}", "server.deleted", None), (f"org:{oid}", "server.deleted", None)]


async def test_transfer_reports_after_commit_to_both_orgs(client, db, gemeldet):
    oid, sid, owner = await _setup(db)
    local = await nodes_service.ensure_local_node(db)
    server = await db.get(Server, sid)
    server.node_id = local.id
    ziel = await make_org(db, "ziel")
    await add_member(db, owner, ziel)
    ziel_id = ziel.id
    standard = (await db.execute(select(Region.id).where(Region.is_default.is_(True)))).scalar_one()
    db.add(OrgRegion(org_id=ziel_id, region_id=standard))
    await db.commit()

    resp = await client.post(
        f"/api/orgs/{oid}/servers/{sid}/transfer", headers=session_headers(owner), json={"target_org_id": ziel_id}
    )
    assert resp.status_code == 200, resp.text
    # Beide Meldungen sehen schon die neue Org; „gelöscht“ geht trotzdem an die alte.
    assert gemeldet == [
        (f"server:{sid}", "server.deleted", ("alt", ziel_id)),
        (f"org:{oid}", "server.deleted", ("alt", ziel_id)),
        (f"server:{sid}", "server.created", ("alt", ziel_id)),
        (f"org:{ziel_id}", "server.created", ("alt", ziel_id)),
    ]
