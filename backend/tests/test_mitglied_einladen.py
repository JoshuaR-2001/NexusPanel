"""Nutzerliste abgreifbar: add_member mit durchgezählter user_id lieferte Name
und E-Mail jedes Kontos; unterschiedliche Fehler verrieten, ob ein Konto existiert.
"""

from sqlalchemy import select

from app.models.org_invite import OrgInvite

from tests.conftest import add_member, make_org, make_user, session_headers


async def _welt(db):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    fremd = await make_user(db, "fremd")  # fremd@example.test, nicht in der Org
    return org, owner, fremd


async def test_user_id_wird_nicht_mehr_akzeptiert_und_nichts_verraten(client, db):
    org, owner, fremd = await _welt(db)
    kopf = session_headers(owner)
    resp = await client.post(f"/api/orgs/{org.id}/members", headers=kopf, json={"user_id": fremd.id, "role": "member"})
    assert resp.status_code == 422, resp.text
    assert "fremd" not in resp.text


async def test_antwort_verraet_nicht_ob_konto_existiert(client, db):
    org, owner, fremd = await _welt(db)
    kopf = session_headers(owner)
    a = await client.post(f"/api/orgs/{org.id}/members", headers=kopf, json={"username": "fremd", "role": "member"})
    b = await client.post(f"/api/orgs/{org.id}/members", headers=kopf, json={"username": "gibtsnicht", "role": "member"})
    c = await client.post(f"/api/orgs/{org.id}/members", headers=kopf, json={"username": "fremd", "role": "member"})  # offen
    assert a.status_code == b.status_code == c.status_code == 201
    assert a.json() == b.json() == c.json()
    assert "fremd@" not in a.text and "email" not in a.json()
    einladungen = (await db.execute(select(OrgInvite))).scalars().all()
    assert len(einladungen) == 1 and einladungen[0].user_id == fremd.id


async def test_einladung_per_email(client, db):
    org, owner, fremd = await _welt(db)
    resp = await client.post(f"/api/orgs/{org.id}/members", headers=session_headers(owner),
                             json={"email": "FREMD@example.test", "role": "member"})
    assert resp.status_code == 201, resp.text
    assert (await db.execute(select(OrgInvite))).scalar_one().user_id == fremd.id


async def test_bereits_mitglied_bleibt_409(client, db):
    org, owner, fremd = await _welt(db)
    await add_member(db, fremd, org, "member")
    resp = await client.post(f"/api/orgs/{org.id}/members", headers=session_headers(owner),
                             json={"username": "fremd", "role": "member"})
    assert resp.status_code == 409
