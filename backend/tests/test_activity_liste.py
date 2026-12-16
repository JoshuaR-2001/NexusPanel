"""Aktivitäts-Liste (Punkt 16): Gesamtzahl mit denselben Bedingungen wie die
Liste, Index (org_id, created_at) am Modell und in der Start-Migration."""

import pytest
from sqlalchemy import event

from app.core.db_migrate import _INDEX_ADDITIONS
from app.models.activity_log import ActivityLog
from app.models.base import get_engine
from tests.conftest import add_member, make_org, make_user, session_headers


@pytest.fixture
async def setup(db):
    anna = await make_user(db, "anna")
    bob = await make_user(db, "bob")
    admin = await make_user(db, "chef", global_role="super_admin")
    eins = await make_org(db, "Eins")
    zwei = await make_org(db, "Zwei")
    await add_member(db, anna, eins, "admin")  # Org-Protokoll (mit IPs) braucht org.settings.view

    def a(user, org, n):
        return [ActivityLog(user_id=user.id, org_id=org.id if org else None, action="x") for _ in range(n)]

    db.add_all(a(anna, eins, 3) + a(bob, eins, 2) + a(bob, zwei, 4) + a(anna, None, 1))
    await db.commit()
    return {"anna": anna, "admin": admin, "eins": eins}


@pytest.fixture
def statements():
    gesehen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        gesehen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    yield gesehen
    event.remove(sync, "before_cursor_execute", mitschreiben)


async def _hole(client, user, query):
    resp = await client.get(f"/api/activity{query}", headers=session_headers(user))
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_org_sicht_zaehlt_nur_die_org(client, setup, statements):
    body = await _hole(client, setup["anna"], f"?org_id={setup['eins'].id}&page_size=2")
    assert len(body["items"]) == 2
    assert body["total"] == 5 and body["total_pages"] == 3
    zaehler = [s for s in statements if "count(" in s and "activity_logs" in s]
    assert len(zaehler) == 1 and "org_id" in zaehler[0]


async def test_eigene_sicht_zaehlt_nur_eigene(client, setup):
    body = await _hole(client, setup["anna"], "")
    assert {x["user_id"] for x in body["items"]} == {setup["anna"].id}
    assert body["total"] == 4 and body["total_pages"] == 1


async def test_super_admin_zaehlt_alles(client, setup):
    body = await _hole(client, setup["admin"], "?page_size=3")
    assert body["total"] == 10 and body["total_pages"] == 4


async def test_fremde_org_verboten(client, setup):
    resp = await client.get("/api/activity?org_id=99999", headers=session_headers(setup["anna"]))
    assert resp.status_code == 403


def test_index_im_modell_und_in_der_migration():
    namen = {i.name: [c.name for c in i.columns] for i in ActivityLog.__table__.indexes}
    assert namen["ix_activity_logs_org_created"] == ["org_id", "created_at"]
    assert ("activity_logs", "ix_activity_logs_org_created") in {(t, n) for t, n, _ in _INDEX_ADDITIONS}
