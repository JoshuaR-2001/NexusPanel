"""Punkt 27: Admin-Orgs-Seite holt die Mitglieder aller Orgs in einer Abfrage statt je Org."""

from sqlalchemy import event

from app.models.base import get_engine
from tests.conftest import add_member, make_org, make_user, session_headers


async def test_alle_mitgliedschaften_wie_einzelabrufe_in_einer_abfrage(client, db):
    admin = await make_user(db, "admin", global_role="super_admin")
    orgs = [await make_org(db, n) for n in ("Eins", "Zwei", "Drei")]
    await add_member(db, await make_user(db, "o1"), orgs[0], "owner")
    await add_member(db, await make_user(db, "m1"), orgs[0], "member")
    await add_member(db, await make_user(db, "a2"), orgs[1], "admin")  # Org ohne Owner
    # Org "Drei" ohne Mitglieder

    erwartet = set()
    for org in orgs:
        resp = await client.get(f"/api/orgs/{org.id}/members", headers=session_headers(admin))
        assert resp.status_code == 200, resp.text
        erwartet |= {(org.id, m["user_id"], m["is_owner"] or m["role"] == "owner") for m in resp.json()}

    gesehen: list[str] = []
    sync = get_engine().sync_engine
    mitschreiben = lambda conn, cursor, statement, *a: gesehen.append(statement.lower())  # noqa: E731
    event.listen(sync, "before_cursor_execute", mitschreiben)
    try:
        resp = await client.get("/api/admin/org-members", headers=session_headers(admin))
    finally:
        event.remove(sync, "before_cursor_execute", mitschreiben)
    assert resp.status_code == 200, resp.text
    assert {(m["org_id"], m["user_id"], m["is_owner"]) for m in resp.json()} == erwartet
    assert len(erwartet) == 3
    assert len([s for s in gesehen if "from org_memberships" in s]) == 1


async def test_nur_super_admin(client, db):
    org = await make_org(db, "Org")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    for rolle in ("user", "super_mod"):
        nutzer = owner if rolle == "user" else await make_user(db, "mod", global_role="super_mod")
        resp = await client.get("/api/admin/org-members", headers=session_headers(nutzer))
        assert resp.status_code == 403, resp.text
