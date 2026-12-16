"""Ticket-Liste schlank (Punkt 15): Sichtbarkeit in einer Abfrage, Gesamtzahl
per COUNT, Obergrenze für `limit`, Liste ohne Log-Anhang."""

import pytest
from sqlalchemy import event

from app.models.base import get_engine
from app.models.ticket import Ticket, TicketLevel
from tests.conftest import add_member, make_org, make_user, session_headers


@pytest.fixture
async def setup(db):
    anna = await make_user(db, "anna")
    bob = await make_user(db, "bob")
    eigen = await make_org(db, "Eigen")      # anna Owner (*)
    verwaltet = await make_org(db, "Verw")   # anna Admin (ticket.view)
    mitglied = await make_org(db, "Mitgl")   # anna Mitglied (kein ticket.view)
    fremd = await make_org(db, "Fremd")      # anna nicht Mitglied
    await add_member(db, anna, eigen, "owner")
    await add_member(db, anna, verwaltet, "admin")
    await add_member(db, anna, mitglied, "member")
    for org in (eigen, verwaltet, mitglied, fremd):
        await add_member(db, bob, org, "member")

    def t(user, org, title):
        return Ticket(
            user_id=user.id, org_id=org.id if org else None, title=title,
            description="d", logs_json='[{"m": "log"}]',
            level=TicketLevel.ORG if org else TicketLevel.SUPER_ADMIN,
        )

    db.add_all([
        t(bob, eigen, "bob-eigen"), t(bob, verwaltet, "bob-verw"),
        t(bob, mitglied, "bob-mitgl"), t(bob, fremd, "bob-fremd"),
        t(bob, None, "bob-ohne"), t(anna, mitglied, "anna-mitgl"),
    ])
    await db.commit()
    return {"anna": anna, "bob": bob}


@pytest.fixture
def statements():
    gesehen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        gesehen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    yield gesehen
    event.remove(sync, "before_cursor_execute", mitschreiben)


async def test_sichtbarkeit_wie_vorher_mit_wenigen_abfragen(client, setup, statements):
    resp = await client.get("/api/tickets", headers=session_headers(setup["anna"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Owner-/Admin-Orgs: alle Tickets; Mitglied-Org und fremde Org: nur eigene
    assert {x["title"] for x in body["tickets"]} == {"bob-eigen", "bob-verw", "anna-mitgl"}
    assert body["total"] == 3
    for x in body["tickets"]:
        assert "logs_json" not in x

    # Rechte: eine Abfrage für alle Mitgliedschaften (vorher 1 + 2 je Org)
    assert sum("org_role_permissions" in s for s in statements) == 1
    assert sum("org_roles" in s and "org_role_permissions" not in s for s in statements) == 0
    # Tickets: Liste + COUNT, ohne den Log-Anhang zu laden
    ticket_abfragen = [s for s in statements if "from tickets" in s]
    assert len(ticket_abfragen) == 2
    assert any("count(" in s for s in ticket_abfragen)
    assert not any("logs_json" in s for s in ticket_abfragen)


async def test_total_zaehlt_ueber_die_seite_hinaus(client, setup):
    resp = await client.get("/api/tickets?limit=1&offset=1", headers=session_headers(setup["anna"]))
    body = resp.json()
    assert len(body["tickets"]) == 1 and body["total"] == 3


async def test_ohne_rechte_nur_eigene(client, setup):
    body = (await client.get("/api/tickets", headers=session_headers(setup["bob"]))).json()
    assert body["total"] == 5


async def test_limit_obergrenze(client, setup):
    headers = session_headers(setup["anna"])
    assert (await client.get("/api/tickets?limit=200", headers=headers)).status_code == 200
    assert (await client.get("/api/tickets?limit=201", headers=headers)).status_code == 422
    assert (await client.get("/api/tickets?offset=-1", headers=headers)).status_code == 422


async def test_einzelansicht_hat_log_anhang(client, setup):
    headers = session_headers(setup["anna"])
    liste = (await client.get("/api/tickets", headers=headers)).json()["tickets"]
    voll = (await client.get(f"/api/tickets/{liste[0]['id']}", headers=headers)).json()
    assert voll["logs_json"] == '[{"m": "log"}]'
