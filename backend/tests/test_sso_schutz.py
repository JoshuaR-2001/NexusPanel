"""Konto-Vorab-Übernahme per SSO und fehlender zweiter Faktor bei SSO-Logins.

Angriff 1: Der Angreifer registriert sich lokal mit der E-Mail des Opfers (die
wird nie verifiziert). Meldet sich das Opfer später per Discord/OIDC an, wurde
seine SSO-Identität automatisch an das Angreifer-Konto gehängt.
Angriff 2: Ein übernommenes Discord-/IdP-Konto reichte, um ein Panel-Konto mit
aktivem 2FA ohne Code zu betreten.
"""

import json

import httpx
import pytest
from sqlalchemy import select

from app.api import discord as discord_api_module
from app.api import oidc as oidc_module
from app.core import totp
from app.models.user import User
from app.services import discord_api, discord_sync

from tests.conftest import make_user, session_headers

OPFER_MAIL = "opfer@example.test"


# ---------- Discord ----------

@pytest.fixture
def discord(monkeypatch):
    profil = {"id": "4242", "username": "opfer", "global_name": "Opfer", "email": OPFER_MAIL, "verified": True}
    monkeypatch.setattr(discord_api_module.settings, "discord_client_id", "cid")
    monkeypatch.setattr(discord_api_module.settings, "discord_client_secret", "sec")

    async def exchange(code, redirect_uri):
        return {"access_token": "tok"}

    async def me(token):
        return profil

    async def sync(db, user):
        class R:
            changed = 0
        return R()

    monkeypatch.setattr(discord_api, "exchange_code", exchange)
    monkeypatch.setattr(discord_api, "get_current_user", me)
    monkeypatch.setattr(discord_sync, "sync_user", sync)
    return profil


def _discord_callback(client, extra=None):
    state = discord_api_module._sign_state("sess", "login", extra)
    client.cookies.set("discord_session", "sess")
    return client.get("/api/auth/discord/callback", params={"code": "c", "state": state}, follow_redirects=False)


async def test_discord_verknuepft_nicht_automatisch_ueber_die_email(client, db, discord):
    angreifer = await make_user(db, "angreifer")
    angreifer.email = OPFER_MAIL  # vorab mit der Adresse des Opfers registriert
    await db.commit()

    resp = await _discord_callback(client)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "SSO_ACCOUNT_EXISTS", resp.text
    await db.refresh(angreifer)
    assert angreifer.discord_id is None
    assert "nx_access" not in resp.cookies


async def test_discord_verknuepfung_nur_aus_dem_profil(client, db, discord):
    nutzer = await make_user(db, "nutzer")
    resp = await _discord_callback(client, {"u": nutzer.id})
    assert resp.status_code in (302, 307), resp.text
    await db.refresh(nutzer)
    assert nutzer.discord_id == "4242"


async def test_discord_login_mit_2fa_verlangt_den_code(client, db, discord):
    nutzer = await make_user(db, "nutzer")
    nutzer.discord_id = "4242"
    nutzer.totp_secret = totp.generate_secret()
    nutzer.totp_enabled = True
    await db.commit()

    resp = await _discord_callback(client)
    assert resp.status_code in (302, 307) and resp.headers["location"] == "/login?sso=totp", resp.text
    assert "nx_access" not in resp.cookies and "nx_sso_totp" in resp.cookies
    # Das Secure-Cookie schickt der Test-Client über http:// nicht von selbst mit.
    pending = {"nx_sso_totp": resp.cookies["nx_sso_totp"]}

    falsch = await client.post("/api/auth/sso/totp", json={"totp_code": "000000"}, cookies=pending)
    assert falsch.status_code == 401 and "Code" in falsch.json()["error"]["message"]
    assert (await client.get("/api/profile")).status_code == 401  # noch keine Sitzung

    richtig = await client.post(
        "/api/auth/sso/totp", json={"totp_code": totp.generate_code(nutzer.totp_secret)}, cookies=pending
    )
    assert richtig.status_code == 200, richtig.text
    kopf = {"Authorization": f"Bearer {richtig.json()['access_token']}"}
    assert (await client.get("/api/profile", headers=kopf)).json()["username"] == "nutzer"


async def test_discord_login_ohne_2fa_wie_bisher(client, db, discord):
    nutzer = await make_user(db, "nutzer")
    nutzer.discord_id = "4242"
    await db.commit()
    resp = await _discord_callback(client)
    assert resp.status_code in (302, 307) and resp.headers["location"] == "/"
    assert "nx_access" in resp.cookies


async def test_sso_totp_ohne_offene_anmeldung(client):
    assert (await client.post("/api/auth/sso/totp", json={"totp_code": "123456"})).status_code == 401


# ---------- OIDC ----------

@pytest.fixture
def oidc(monkeypatch):
    userinfo = {"sub": "idp-1", "email": OPFER_MAIL, "email_verified": True, "preferred_username": "opfer"}

    async def config():
        return {"authorization_endpoint": "https://idp/auth", "token_endpoint": "https://idp/token",
                "userinfo_endpoint": "https://idp/userinfo"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(200, json=userinfo)

    echt = httpx.AsyncClient
    monkeypatch.setattr(oidc_module, "_get_oidc_config", config)
    monkeypatch.setattr(oidc_module.httpx, "AsyncClient", lambda **kw: echt(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(oidc_module.settings, "oidc_client_id", "cid")
    return userinfo


def _oidc_callback(client, extra=None):
    state = oidc_module._sign_state("sess", extra)
    client.cookies.set("session_id", "sess")
    return client.get("/api/auth/oidc/callback", params={"code": "c", "state": state}, follow_redirects=False)


async def test_oidc_verknuepft_nicht_automatisch_ueber_die_email(client, db, oidc):
    angreifer = await make_user(db, "angreifer")
    angreifer.email = OPFER_MAIL
    await db.commit()
    resp = await _oidc_callback(client)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "SSO_ACCOUNT_EXISTS", resp.text
    await db.refresh(angreifer)
    assert angreifer.oidc_sub is None


async def test_oidc_link_aus_dem_profil_und_2fa(client, db, oidc):
    nutzer = await make_user(db, "nutzer")
    start = await client.get("/api/auth/oidc/link", headers=session_headers(nutzer), follow_redirects=False)
    assert start.status_code in (302, 307) and "state=" in start.headers["location"]

    resp = await _oidc_callback(client, {"u": nutzer.id})
    assert resp.status_code in (302, 307) and resp.headers["location"] == "/profile"
    await db.refresh(nutzer)
    assert nutzer.oidc_sub == "idp-1"

    nutzer.totp_secret = totp.generate_secret()
    nutzer.totp_enabled = True
    await db.commit()
    resp = await _oidc_callback(client)
    assert resp.headers["location"] == "/login?sso=totp" and "nx_access" not in resp.cookies


async def test_oidc_neuer_nutzer_wird_angelegt(client, db, oidc):
    resp = await _oidc_callback(client)
    assert resp.status_code in (302, 307) and resp.headers["location"] == "/", resp.text
    user = (await db.execute(select(User).where(User.oidc_sub == "idp-1"))).scalar_one()
    assert user.email == OPFER_MAIL
