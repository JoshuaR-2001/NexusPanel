"""Vorlagenlisten schlank (Punkt 14): Listen nur mit Kartenfeldern,
Einzelheiten über den Einzelabruf; API-Schlüssel behalten die volle Liste."""

import pytest

from app.models.org_template import OrgTemplate
from tests.conftest import add_member, bearer, make_org, make_user, session_headers

KARTE = {
    "id", "slug", "name", "description", "category", "icon", "visibility",
    "beta", "image", "routing", "version", "scope", "org_id", "tab_count",
}


@pytest.fixture
async def setup(db):
    user = await make_user(db, "alice")
    org = await make_org(db, "OrgA")
    await add_member(db, user, org, "owner")
    for org_id, slug in ((None, "sys_spiel"), (org.id, "eigenes")):
        db.add(OrgTemplate(
            org_id=org_id, slug=slug, name=slug.title(), image="img/spiel:1.2",
            visibility="system" if org_id is None else "private",
            command_template="x" * 5000,
            config_fields=[{"key": "A", "default": "1"}],
            environment={"PASS": "geheim"},
            tabs=[{"type": "builtin:console"}, {"type": "builtin:files"}],
        ))
    await db.commit()
    return {"user": user, "org": org}


def _volle(client_json, slug):
    return next(t for t in client_json if t["slug"] == slug)


async def test_listen_liefern_nur_kartenfelder(client, setup):
    headers = session_headers(setup["user"])
    org_id = setup["org"].id
    for url in (f"/api/templates?org_id={org_id}", f"/api/orgs/{org_id}/templates"):
        resp = await client.get(url, headers=headers)
        assert resp.status_code == 200, resp.text
        liste = resp.json()
        assert {t["slug"] for t in liste} >= {"sys_spiel", "eigenes"}
        for t in liste:
            assert set(t) == KARTE, url
        karte = _volle(liste, "eigenes")
        assert karte["tab_count"] == 2
        assert karte["scope"] == "org" and karte["image"] == "img/spiel:1.2"


async def test_einzelabruf_hat_weiter_alle_felder(client, setup):
    headers = session_headers(setup["user"])
    org_id = setup["org"].id
    karte = _volle((await client.get(f"/api/orgs/{org_id}/templates", headers=headers)).json(), "eigenes")
    voll = (await client.get(f"/api/orgs/{org_id}/templates/{karte['id']}", headers=headers)).json()
    assert voll["config_fields"] == [{"key": "A", "default": "1"}]
    assert {k: voll[k] for k in KARTE - {"tab_count"}} == {k: karte[k] for k in KARTE - {"tab_count"}}
    sys_voll = (await client.get("/api/templates/sys_spiel", headers=headers)).json()
    assert sys_voll["command_template"] == "x" * 5000


async def test_api_schluessel_bekommt_volle_liste(client, setup):
    resp = await client.post(
        "/api/api-keys",
        json={"name": "ci-bot", "scopes": ["lesen"], "org_ids": [setup["org"].id]},
        headers=session_headers(setup["user"]),
    )
    assert resp.status_code == 201, resp.text
    liste = (await client.get(
        f"/api/templates?org_id={setup['org'].id}", headers=bearer(resp.json()["key"])
    )).json()
    voll = _volle(liste, "eigenes")
    assert voll["environment"] == {"PASS": "geheim"}
    assert len(voll["tabs"]) == 2 and "tab_count" not in voll
