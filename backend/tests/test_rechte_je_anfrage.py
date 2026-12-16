"""Rechteprüfung je Anfrage einmal laden (Punkt 18): Mitgliedschaft, Rolle und
Rechte in einer Abfrage, innerhalb einer Anfrage wiederverwendet — Ergebnis
und Fehlermeldungen unverändert."""

import pytest
from sqlalchemy import event, select

from app.core.permissions import resolve_permissions
from app.models.base import get_engine
from app.models.org_role import OrgRole
from app.models.organization import OrgMembership
from tests.conftest import add_member, make_org, make_server, make_user, session_headers


@pytest.fixture
async def setup(db):
    anna = await make_user(db, "anna")
    fremd = await make_user(db, "fremd")
    org = await make_org(db, "Org")
    await add_member(db, anna, org, "viewer")
    server = await make_server(db, org, "s1")
    return {"anna": anna, "fremd": fremd, "org": org, "server": server}


@pytest.fixture
def statements():
    gesehen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        gesehen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    yield gesehen
    event.remove(sync, "before_cursor_execute", mitschreiben)


def _url(s):
    return f"/api/orgs/{s['org'].id}/servers/{s['server'].id}/schedules"


async def test_mitgliedschaft_und_rechte_eine_abfrage(client, setup, statements):
    resp = await client.get(_url(setup), headers=session_headers(setup["anna"]))
    assert resp.status_code == 200, resp.text
    # get_org_membership + _check_perm_async: vorher Mitgliedschaft 2× und
    # Rolle/Rechte getrennt, jetzt eine Abfrage für alles
    rechte = [s for s in statements if "org_memberships" in s or "org_role" in s]
    assert len(rechte) == 1, rechte


async def test_fehlende_berechtigung_wie_vorher(client, setup, db):
    # Viewer hat kein server.schedules
    resp = await client.post(
        _url(setup), headers=session_headers(setup["anna"]),
        json={"name": "x", "action": "restart", "cron_expression": "0 4 * * *"},
    )
    assert resp.status_code == 403
    assert "server.schedules" in resp.text


async def test_nichtmitglied_wie_vorher(client, setup):
    resp = await client.get(_url(setup), headers=session_headers(setup["fremd"]))
    assert resp.status_code == 404


async def test_ohne_anfrage_kein_zwischenspeicher(db, setup):
    """Sitzungen außerhalb einer Anfrage (WebSocket, Hintergrund) laden jedes Mal neu."""
    anna, org = setup["anna"], setup["org"]
    assert (await resolve_permissions(db, anna, org.id)).role_slug == "viewer"
    m = (await db.execute(select(OrgMembership).where(OrgMembership.user_id == anna.id))).scalar_one()
    await db.delete(m)
    await db.commit()
    assert (await resolve_permissions(db, anna, org.id)).role_slug is None


async def test_schreiben_in_der_anfrage_leert_zwischenspeicher(db, setup):
    anna, org = setup["anna"], setup["org"]
    db.info["mitgliedschaften"] = {}  # wie in get_db
    assert (await resolve_permissions(db, anna, org.id)).role_slug == "viewer"
    admin = (await db.execute(
        select(OrgRole).where(OrgRole.org_id == org.id, OrgRole.slug == "admin")
    )).scalar_one()
    m = (await db.execute(select(OrgMembership).where(OrgMembership.user_id == anna.id))).scalar_one()
    m.role_id = admin.id
    await db.flush()
    assert (await resolve_permissions(db, anna, org.id)).role_slug == "admin"
