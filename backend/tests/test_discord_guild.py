"""Fremde Discord-Guild bindbar: guild_id im Bot-Callback war ein unsignierter
Query-Parameter. Wer in der eigenen Org `org.discord` hatte, konnte jede Guild
binden, in der der Panel-Bot sitzt — und deren Rollen und Mitglieder lesen.
"""

import pytest
from sqlalchemy import select

from app.api import discord as discord_module
from app.models.discord import OrgDiscordGuild
from app.services import discord_api

from tests.conftest import add_member, make_org, make_user

FREMD = "999000"   # Guild eines anderen Kunden, Bot ist dort
EIGEN = "111000"   # Guild, in der der Nutzer „Server verwalten“ hat


@pytest.fixture
def discord(monkeypatch):
    monkeypatch.setattr(discord_module.settings, "discord_client_id", "cid")
    monkeypatch.setattr(discord_module.settings, "discord_client_secret", "sec")
    monkeypatch.setattr(discord_module.settings, "discord_bot_token", "bot")
    getauscht = []

    async def exchange(code, redirect_uri):
        getauscht.append((code, redirect_uri))
        return {"access_token": "user-token"}

    async def guilds(token, guild_id):
        return guild_id == EIGEN

    async def guild(guild_id):
        return {"id": guild_id, "name": f"Guild {guild_id}", "icon": None}

    monkeypatch.setattr(discord_api, "exchange_code", exchange)
    monkeypatch.setattr(discord_api, "user_manages_guild", guilds)
    monkeypatch.setattr(discord_api, "get_guild", guild)
    return getauscht


async def _callback(client, org_id, user_id, **params):
    state = discord_module._sign_state("sess", "bot", {"o": org_id, "u": user_id})
    client.cookies.set("discord_session", "sess")
    return await client.get(
        "/api/discord/bot-callback", params={"state": state, **params}, follow_redirects=False
    )


@pytest.fixture
async def welt(db):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    return org, owner


async def test_fremde_guild_wird_abgelehnt(client, db, discord, welt):
    org, owner = welt
    resp = await _callback(client, org.id, owner.id, guild_id=FREMD, code="c")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "DISCORD_GUILD_FORBIDDEN", resp.text
    assert (await db.execute(select(OrgDiscordGuild))).scalars().all() == []


async def test_ohne_code_keine_bindung(client, db, discord, welt):
    org, owner = welt
    resp = await _callback(client, org.id, owner.id, guild_id=EIGEN)
    assert resp.status_code == 401
    assert (await db.execute(select(OrgDiscordGuild))).scalars().all() == []


async def test_eigene_guild_wird_gebunden(client, db, discord, welt):
    org, owner = welt
    resp = await _callback(client, org.id, owner.id, guild_id=EIGEN, code="c")
    assert resp.status_code in (302, 307), resp.text
    link = (await db.execute(select(OrgDiscordGuild))).scalar_one()
    assert link.guild_id == EIGEN and link.org_id == org.id
    assert discord == [("c", f"https://{discord_module.settings.nexus_domain}/api/discord/bot-callback")]


def test_invite_url_fragt_guilds_scope_an():
    url = discord_api.bot_invite_url("st", "https://p/cb")
    assert "scope=bot+identify+guilds" in url


async def test_manage_guild_bit_wird_geprueft(monkeypatch):
    import httpx

    antwort = [
        {"id": EIGEN, "permissions": str(1 << 5), "owner": False},
        {"id": FREMD, "permissions": str(1 << 10), "owner": False},  # nur VIEW_CHANNEL
        {"id": "5", "permissions": "0", "owner": True},
    ]
    echt = httpx.AsyncClient
    monkeypatch.setattr(
        discord_api.httpx, "AsyncClient",
        lambda **kw: echt(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=antwort)), **kw),
    )
    assert await discord_api.user_manages_guild("t", EIGEN) is True
    assert await discord_api.user_manages_guild("t", FREMD) is False
    assert await discord_api.user_manages_guild("t", "5") is True
    assert await discord_api.user_manages_guild("t", "unbekannt") is False
