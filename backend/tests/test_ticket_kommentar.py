"""Eigener Kommentar (Punkt 25): die POST-Antwort trägt den Benutzernamen wie
die Liste, damit das Frontend sie anhängen kann statt die Liste neu zu laden."""

from app.models.ticket import Ticket, TicketLevel
from tests.conftest import make_user, session_headers


async def test_antwort_gleicht_dem_listeneintrag(client, db):
    anna = await make_user(db, "anna")
    ticket = Ticket(
        user_id=anna.id, org_id=None, title="t", description="d",
        level=TicketLevel.SUPER_ADMIN,
    )
    db.add(ticket)
    await db.commit()
    headers = session_headers(anna)

    resp = await client.post(
        f"/api/tickets/{ticket.id}/comments", json={"content": "hallo"}, headers=headers,
    )
    assert resp.status_code == 201, resp.text
    neu = resp.json()
    assert neu["username"] == "anna"

    liste = (await client.get(f"/api/tickets/{ticket.id}/comments", headers=headers)).json()
    assert liste == [neu]
