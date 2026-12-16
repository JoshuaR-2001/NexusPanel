"""Discord-REST-Client (kein Gateway, kein Dauerprozess).

Bewusst nur REST: der Rollen-Sync läuft beim Login und auf Knopfdruck, dafür
braucht es keine WebSocket-Gateway-Verbindung und keinen zweiten Container.
Preis dieser Entscheidung: Rollenänderungen in Discord wirken erst beim
nächsten Login bzw. Sync, nicht sofort.

Alle Aufrufe haben ein hartes Timeout und `follow_redirects=False` — die
Discord-API leitet nicht um, ein Redirect wäre also ein Anzeichen für etwas
Unerwartetes, dem wir nicht still folgen wollen.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from app.core.config import settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)

API_BASE = "https://discord.com/api/v10"
OAUTH_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"

# Discord antwortet normalerweise in <300 ms. 10 s ist reichlich und
# verhindert, dass ein hängender Aufruf einen Login blockiert.
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Bei 429 einmal warten und wiederholen. Mehr Versuche lohnen nicht: der
# Sync läuft im Request-Pfad eines Logins, da darf nicht minutenlang gewartet
# werden. Discords `retry_after` wird respektiert, aber gedeckelt.
_MAX_RETRY_AFTER_SECONDS = 5.0

# Mitgliederliste: Discord erlaubt max. 1000 pro Seite. Die Gesamtobergrenze
# begrenzt Requests und Speicher bei sehr großen Servern (5 Seiten).
_MEMBER_PAGE_SIZE = 1000
_MAX_MEMBERS = 5000


class DiscordApiError(AppError):
    """Fehler beim Reden mit der Discord-API."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__("DISCORD_API_ERROR", message, status_code)


def _bot_headers() -> dict[str, str]:
    if not settings.discord_bot_token:
        raise DiscordApiError("Discord-Bot ist nicht konfiguriert", 400)
    return {
        "Authorization": f"Bot {settings.discord_bot_token}",
        # Discord bittet ausdrücklich um einen aussagekräftigen User-Agent.
        "User-Agent": "NexusPanel (https://github.com/JoshuaR-2001/NexusPanel, 1.0)",
    }


async def _request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    **kwargs,
) -> httpx.Response:
    """Ein Aufruf mit einmaligem Retry bei 429."""
    url = f"{API_BASE}{path}"
    resp = await client.request(method, url, headers=headers, **kwargs)

    if resp.status_code == 429:
        retry_after = _MAX_RETRY_AFTER_SECONDS
        try:
            retry_after = min(float(resp.json().get("retry_after", 1.0)), _MAX_RETRY_AFTER_SECONDS)
        except Exception:
            pass
        logger.warning("Discord Rate-Limit auf %s, warte %.2fs", path, retry_after)
        await asyncio.sleep(retry_after)
        resp = await client.request(method, url, headers=headers, **kwargs)

    return resp


# ============================================================
# OAuth (User-Kontext)
# ============================================================

async def exchange_code(code: str, redirect_uri: str) -> dict:
    """Authorization Code gegen Access-Token tauschen."""
    if not settings.discord_login_enabled:
        raise DiscordApiError("Discord-Login ist nicht konfiguriert", 400)

    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(
            client,
            "POST",
            "/oauth2/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            auth=(settings.discord_client_id, settings.discord_client_secret),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    if resp.status_code != 200:
        # Der Response-Body kann den Code enthalten — nicht mitloggen.
        logger.warning("Discord Token-Austausch fehlgeschlagen: HTTP %s", resp.status_code)
        raise DiscordApiError("Token-Austausch mit Discord fehlgeschlagen", 400)
    return resp.json()


async def get_current_user(access_token: str) -> dict:
    """`GET /users/@me` im User-Kontext.

    Liefert u. a. `id`, `username`, `global_name`, `email`, `verified`.
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(
            client,
            "GET",
            "/users/@me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resp.status_code != 200:
        raise DiscordApiError("Discord-Benutzerdaten konnten nicht gelesen werden", 400)
    return resp.json()


# Discord-Permission-Bit „Server verwalten“ (MANAGE_GUILD); ADMINISTRATOR schließt es ein.
PERMISSION_MANAGE_GUILD = 1 << 5
PERMISSION_ADMINISTRATOR = 1 << 3


async def user_manages_guild(access_token: str, guild_id: str) -> bool:
    """Hat der Nutzer (User-Token, Scope `guilds`) in dieser Guild „Server verwalten“?

    `GET /users/@me/guilds` liefert je Guild die Permissions des Nutzers als
    Dezimalstring. Ohne Treffer oder ohne das Bit: False.
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(
            client, "GET", "/users/@me/guilds", headers={"Authorization": f"Bearer {access_token}"}
        )
    if resp.status_code != 200:
        raise DiscordApiError("Discord-Serverliste des Nutzers konnte nicht gelesen werden", 400)
    for guild in resp.json() if isinstance(resp.json(), list) else []:
        if str(guild.get("id")) != str(guild_id):
            continue
        try:
            perms = int(guild.get("permissions") or 0)
        except (TypeError, ValueError):
            return False
        return bool(guild.get("owner")) or bool(perms & (PERMISSION_MANAGE_GUILD | PERMISSION_ADMINISTRATOR))
    return False


# ============================================================
# Bot-Kontext
# ============================================================

async def get_guild(guild_id: str) -> dict | None:
    """Guild-Metadaten. None, wenn der Bot nicht (mehr) im Server ist."""
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(client, "GET", f"/guilds/{guild_id}", headers=_bot_headers())
    if resp.status_code in (403, 404):
        return None
    if resp.status_code != 200:
        raise DiscordApiError(f"Discord-Server konnte nicht gelesen werden (HTTP {resp.status_code})")
    return resp.json()


async def get_guild_roles(guild_id: str) -> list[dict]:
    """Alle Rollen eines Guilds (für die Mapping-Auswahl).

    Gefiltert wird bewusst nichts weg außer `@everyone`: die Rolle hat immer
    die Guild-ID als Rollen-ID und trifft jedes Mitglied — ein Mapping darauf
    wäre gleichbedeutend mit „jeder im Server wird Org-Mitglied" und damit
    fast sicher ein Versehen.
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(client, "GET", f"/guilds/{guild_id}/roles", headers=_bot_headers())
    if resp.status_code in (403, 404):
        raise DiscordApiError(
            "Der Bot ist nicht mehr in diesem Discord-Server oder hat keinen Zugriff", 404
        )
    if resp.status_code != 200:
        raise DiscordApiError(f"Discord-Rollen konnten nicht gelesen werden (HTTP {resp.status_code})")

    roles = resp.json()
    if not isinstance(roles, list):
        raise DiscordApiError("Unerwartete Antwort von Discord (Rollenliste)")

    return [
        {
            "id": str(r.get("id")),
            "name": r.get("name") or "",
            "color": r.get("color") or 0,
            "position": r.get("position") or 0,
            "managed": bool(r.get("managed")),
        }
        for r in roles
        if str(r.get("id")) != str(guild_id)  # @everyone aussortieren
    ]


async def get_guild_member(guild_id: str, discord_user_id: str) -> dict | None:
    """Member-Objekt eines Users in einem Guild.

    Rückgabe `None` bedeutet ausdrücklich „ist kein Mitglied dieses Servers"
    (HTTP 404) — das ist ein normaler Zustand und kein Fehler. Der Sync
    behandelt es als „hat dort keine Rollen".
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        resp = await _request(
            client,
            "GET",
            f"/guilds/{guild_id}/members/{discord_user_id}",
            headers=_bot_headers(),
        )
    if resp.status_code == 404:
        return None
    if resp.status_code == 403:
        raise DiscordApiError(
            "Der Bot hat keinen Zugriff auf die Mitglieder dieses Discord-Servers", 403
        )
    if resp.status_code != 200:
        raise DiscordApiError(f"Discord-Mitglied konnte nicht gelesen werden (HTTP {resp.status_code})")
    return resp.json()


async def list_guild_members(guild_id: str) -> list[dict]:
    """Alle Mitglieder eines Guilds (paginiert), Bots aussortiert.

    Discord liefert maximal 1000 pro Aufruf und paginiert über `after` mit der
    höchsten bisher gesehenen User-ID (Snowflakes sind aufsteigend sortierbar).

    Braucht **SERVER MEMBERS INTENT** in der Application. Ohne den Schalter
    antwortet Discord mit HTTP 403 — das wird als sprechender Fehler
    weitergegeben, weil es die häufigste Fehlkonfiguration ist.

    Harte Obergrenze `_MAX_MEMBERS`: ein sehr großer Server soll nicht
    unbegrenzt Requests und Speicher verursachen. Wird sie erreicht, liefert die
    Funktion die bis dahin gelesenen Mitglieder und der Aufrufer erfährt es über
    `len(result) >= _MAX_MEMBERS`.
    """
    out: list[dict] = []
    after = "0"

    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        while len(out) < _MAX_MEMBERS:
            resp = await _request(
                client,
                "GET",
                f"/guilds/{guild_id}/members",
                headers=_bot_headers(),
                params={"limit": _MEMBER_PAGE_SIZE, "after": after},
            )
            if resp.status_code == 403:
                raise DiscordApiError(
                    "Discord verweigert die Mitgliederliste. Aktiviere in der "
                    "Discord-Application unter Bot -> Privileged Gateway Intents "
                    "den Schalter SERVER MEMBERS INTENT.",
                    403,
                )
            if resp.status_code == 404:
                raise DiscordApiError(
                    "Der Bot ist nicht mehr in diesem Discord-Server", 404
                )
            if resp.status_code != 200:
                raise DiscordApiError(
                    f"Mitgliederliste konnte nicht gelesen werden (HTTP {resp.status_code})"
                )

            page = resp.json()
            if not isinstance(page, list) or not page:
                break

            for m in page:
                user = m.get("user") or {}
                uid = str(user.get("id") or "")
                if not uid:
                    continue
                # Bots nie provisionieren — sie sind keine Personen und hätten
                # im Panel nichts zu suchen.
                if user.get("bot"):
                    continue
                out.append(
                    {
                        "discord_id": uid,
                        "username": user.get("username") or "",
                        "global_name": user.get("global_name") or None,
                        "nick": m.get("nick") or None,
                        "roles": {str(r) for r in (m.get("roles") or [])},
                    }
                )

            # Weiterblättern anhand der höchsten User-ID dieser Seite.
            last_id = max((str((m.get("user") or {}).get("id") or "0") for m in page), key=int)
            if len(page) < _MEMBER_PAGE_SIZE:
                break
            after = last_id

    return out


async def send_direct_message(discord_user_id: str, content: str) -> bool:
    """Direktnachricht vom Panel-Bot an eine Person. True bei Erfolg.

    Zwei Aufrufe: erst einen DM-Kanal öffnen (`POST /users/@me/channels`), dann
    die Nachricht hineinschreiben. Discord liefert für einen bereits offenen
    Kanal denselben Kanal zurück, der erste Aufruf ist also unschädlich zu
    wiederholen.

    Scheitert bewusst leise: eine Person kann DMs von Server-Mitgliedern
    abgeschaltet haben (Discord antwortet dann mit 403), und keinen Grund gibt
    es, deswegen einen Sicherheitspfad abzubrechen.
    """
    if not settings.discord_bot_enabled or not discord_user_id:
        return False

    # Discord lehnt Nachrichten über 2000 Zeichen ab.
    body = content[:1990]

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
            channel_resp = await _request(
                client,
                "POST",
                "/users/@me/channels",
                headers={**_bot_headers(), "Content-Type": "application/json"},
                json={"recipient_id": str(discord_user_id)},
            )
            if channel_resp.status_code not in (200, 201):
                logger.info(
                    "Discord-DM: Kanal konnte nicht geöffnet werden (HTTP %s)",
                    channel_resp.status_code,
                )
                return False

            channel_id = channel_resp.json().get("id")
            if not channel_id:
                return False

            msg_resp = await _request(
                client,
                "POST",
                f"/channels/{channel_id}/messages",
                headers={**_bot_headers(), "Content-Type": "application/json"},
                json={"content": body},
            )
        if msg_resp.status_code not in (200, 201):
            logger.info("Discord-DM nicht zugestellt (HTTP %s)", msg_resp.status_code)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 — Zustellung ist bestenfalls-Zusage
        logger.warning("Discord-DM fehlgeschlagen (%s): %s", type(exc).__name__, exc)
        return False


def bot_invite_url(state: str, redirect_uri: str) -> str:
    """Invite-URL für den Panel-Bot.

    `scope=bot` + `response_type=code` mit `redirect_uri` sorgt dafür, dass
    Discord nach dem Hinzufügen zu **uns** zurückleitet und die `guild_id` als
    Query-Parameter mitgibt. Die `guild_id` ist aber nur ein unsignierter
    Query-Parameter — wer den Callback selbst aufruft, kann jede Guild nennen,
    in der der Bot bereits sitzt. Deshalb zusätzlich `identify guilds`: mit dem
    `code` holt der Callback einen User-Token und prüft über
    `/users/@me/guilds`, dass die handelnde Person in **dieser** Guild „Server
    verwalten“ hat (`user_manages_guild`).

    `permissions=0`: der Bot braucht keine einzige Guild-Permission. Das Lesen
    der Rollen und Mitglieder läuft über den Bot-Token und die
    Server-Members-Intent-Einstellung der Application, nicht über
    Rollen-Rechte im Server.
    """
    from urllib.parse import urlencode

    params = {
        "client_id": settings.discord_client_id,
        "scope": "bot identify guilds",
        "permissions": "0",
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": state,
        # Kein `guild_id`-Parameter: der Owner soll den Server im
        # Discord-Dialog selbst wählen.
        "integration_type": "0",  # 0 = Guild-Install
    }
    return f"{OAUTH_AUTHORIZE_URL}?{urlencode(params)}"


def avatar_url(discord_user: dict) -> str | None:
    """CDN-URL des Avatars, falls gesetzt."""
    user_id = discord_user.get("id")
    avatar = discord_user.get("avatar")
    if not user_id or not avatar:
        return None
    ext = "gif" if str(avatar).startswith("a_") else "png"
    return f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.{ext}?size=128"
