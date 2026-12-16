"""Discord-Anmeldung, Bot-Invite pro Org und Rollen-Mapping.

Drei Flows, die klar getrennt gehalten werden:

1. **Login** (`/api/auth/discord/*`) — panel-weit, eine Discord-Application.
   Beim Klick auf „Mit Discord anmelden" ist noch unbekannt, zu welcher Org die
   Person gehört; es gibt also nichts, woraus sich eine org-spezifische
   Client-ID ableiten ließe. Der Login ist deshalb zwangsläufig panel-weit.

2. **Bot-Invite / Guild-Bindung** (`/api/orgs/{org_id}/discord/*` +
   `/api/discord/bot-callback`) — pro Org. Die Guild-ID kommt ausschließlich aus
   Discords Redirect. Es gibt bewusst **keinen** Endpunkt, der eine getippte
   Guild-ID annimmt: Discord lässt den Invite-Flow nur zu, wenn die handelnde
   Person im Ziel-Server „Server verwalten" hat, und genau darauf ruht die
   Absicherung. Guild-IDs sind nicht geheim.

3. **Rollen-Mapping** — pro Bindung. Mehrere Orgs dürfen denselben Guild binden;
   die Mappings sind getrennt, ein Konflikt kann nicht entstehen.

State-Handling ist von `api/oidc.py` übernommen (HMAC-signiert, an eine
Session-Cookie-ID gebunden, TTL 10 min) — ein abgefangener State allein ist
damit nutzlos.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.errors import AppError, ConflictError, NotFoundError, UnauthorizedError
from app.core.permissions import SYSTEM_ROLE_OWNER, check_permission_async
from app.models.base import get_db
from app.models.discord import OrgDiscordGuild, OrgDiscordRoleMap
from app.models.org_role import OrgRole
from app.models.user import User
from app.schemas.discord import (
    DiscordAccountOut, DiscordRoleOut, DiscordStatusOut, GuildLinkOut,
    GuildLinkUpdate, RoleMappingOut, RoleMappingsIn,
)
from app.services import discord_api, discord_provision, discord_sync

logger = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/api/auth/discord", tags=["Discord"])
org_router = APIRouter(prefix="/api/orgs/{org_id}/discord", tags=["Discord"])
# Der Bot-Callback kann nicht unter /api/orgs/{org_id} liegen: Discord ruft eine
# fest registrierte Redirect-URI auf, die Org steckt im signierten State.
callback_router = APIRouter(prefix="/api/discord", tags=["Discord"])

_STATE_TTL_SECONDS = 600
_SESSION_COOKIE = "discord_session"


# ============================================================
# State-Signatur (wie api/oidc.py)
# ============================================================

def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(value: str) -> bytes:
    pad = (-len(value)) % 4
    return base64.urlsafe_b64decode(value + ("=" * pad))


def _sign_state(session_id: str, purpose: str, extra: dict | None = None) -> str:
    """Signierter State. `purpose` verhindert, dass ein Login-State im
    Bot-Callback wiederverwendet werden kann (und umgekehrt)."""
    payload = {
        "n": secrets.token_urlsafe(16),
        "s": session_id,
        "p": purpose,
        "t": int(time.time()),
    }
    if extra:
        payload.update(extra)
    payload_b = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    sig = hmac.new(settings.secret_key.encode(), payload_b, hashlib.sha256).digest()
    return f"{_b64u_encode(payload_b)}.{_b64u_encode(sig)}"


def _verify_state(state: str, expected_session_id: str, purpose: str) -> dict | None:
    """Prüft Signatur, TTL, Session-Bindung und Zweck. Gibt das Payload zurück."""
    try:
        payload_b64, sig_b64 = state.split(".", 1)
        payload_b = _b64u_decode(payload_b64)
        sig = _b64u_decode(sig_b64)
    except Exception:
        return None

    expected_sig = hmac.new(settings.secret_key.encode(), payload_b, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected_sig):
        return None

    try:
        payload = json.loads(payload_b)
    except json.JSONDecodeError:
        return None

    iat = payload.get("t")
    if not isinstance(iat, int) or time.time() - iat > _STATE_TTL_SECONDS:
        return None
    if payload.get("s") != expected_session_id:
        return None
    if payload.get("p") != purpose:
        return None
    return payload


def _redirect_uri(path: str) -> str:
    return f"https://{settings.nexus_domain}{path}"


_LOGIN_REDIRECT_PATH = "/api/auth/discord/callback"
_BOT_REDIRECT_PATH = "/api/discord/bot-callback"


def _set_session_cookie(response: Response, session_id: str) -> None:
    response.set_cookie(
        key=_SESSION_COOKIE,
        value=session_id,
        httponly=True,
        secure=True,
        # `lax` statt `strict`: der Callback kommt als Top-Level-Navigation von
        # discord.com zurück — bei `strict` würde der Browser das Cookie nicht
        # mitsenden und jeder Login schlüge fehl.
        samesite="lax",
        max_age=_STATE_TTL_SECONDS,
        path="/",
    )


# ============================================================
# 1. Login
# ============================================================

@auth_router.get("/status", response_model=DiscordStatusOut)
async def discord_status() -> DiscordStatusOut:
    """Ob Login-Knopf und Bot-Funktionen angeboten werden sollen.

    Absichtlich ohne Auth: das Frontend fragt es auf der Login-Seite ab. Die
    Antwort enthält nur zwei Booleans, keine Zugangsdaten.
    """
    return DiscordStatusOut(
        login_enabled=settings.discord_login_enabled,
        bot_enabled=settings.discord_bot_enabled,
    )


@auth_router.get("/login")
async def discord_login(request: Request) -> RedirectResponse:
    """Weiterleitung zu Discord."""
    if not settings.discord_login_enabled:
        raise AppError("DISCORD_NOT_CONFIGURED", "Discord-Login ist nicht konfiguriert", 400)

    session_id = request.cookies.get(_SESSION_COOKIE) or secrets.token_urlsafe(16)
    params = {
        "client_id": settings.discord_client_id,
        "response_type": "code",
        # `identify` = Discord-ID und Name, `email` = E-Mail für die Verknüpfung
        # mit bestehenden Accounts. Kein `guilds` — die Rollen liest der Bot,
        # nicht der User-Token.
        "scope": "identify email",
        "redirect_uri": _redirect_uri(_LOGIN_REDIRECT_PATH),
        "state": _sign_state(session_id, "login"),
        "prompt": "none",
    }
    response = RedirectResponse(url=f"{discord_api.OAUTH_AUTHORIZE_URL}?{urlencode(params)}")
    _set_session_cookie(response, session_id)
    return response


@auth_router.get("/callback")
async def discord_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Discord-Callback: Account finden/anlegen, einloggen, Rollen syncen."""
    session_id = request.cookies.get(_SESSION_COOKIE, "")
    payload = _verify_state(state, session_id, "login") if session_id else None
    if payload is None:
        raise UnauthorizedError("Ungültiger oder abgelaufener state-Parameter")

    tokens = await discord_api.exchange_code(code, _redirect_uri(_LOGIN_REDIRECT_PATH))
    profile = await discord_api.get_current_user(tokens["access_token"])

    discord_id = str(profile.get("id") or "")
    if not discord_id:
        raise AppError("DISCORD_NO_ID", "Discord lieferte keine Benutzer-ID", 400)

    email = (profile.get("email") or "").strip().lower()
    email_verified = bool(profile.get("verified"))
    display_name = profile.get("global_name") or profile.get("username") or f"discord_{discord_id}"

    existing_link = (
        await db.execute(select(User).where(User.discord_id == discord_id))
    ).scalar_one_or_none()

    # Verknüpfungs-Flow: die User-ID steckt im signierten State (`/link`).
    link_user_id = payload.get("u")
    if link_user_id is not None:
        if existing_link is not None and existing_link.id != link_user_id:
            raise ConflictError(
                "Dieses Discord-Konto ist bereits mit einem anderen Panel-Account verknüpft"
            )
        user = await db.get(User, int(link_user_id))
        if user is None or not user.is_active:
            raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")
        user.discord_id = discord_id
        user.discord_username = display_name[:64]
        try:
            await discord_sync.sync_user(db, user)
        except Exception as exc:
            logger.warning("Rollen-Sync nach Verknüpfung (User %s) fehlgeschlagen: %s", user.id, exc)
        await log_activity(
            db, user.id, "user.discord.link", target_type="user", target_id=user.id,
            details={"discord_id": discord_id},
        )
        await db.commit()
        redirect = RedirectResponse(url="/profile")
        redirect.delete_cookie(_SESSION_COOKIE, path="/")
        return redirect

    user = existing_link

    if user is None and email:
        # Keine automatische Verknüpfung über die E-Mail — die lokale Adresse
        # wird nie verifiziert. Wer sie als Erster bei der Registrierung
        # einträgt, hätte sonst das Konto, in dem der echte Inhaber per SSO
        # landet (Konto-Vorab-Übernahme). Verknüpfen geht nur aus dem
        # eingeloggten Profil heraus (`/link`).
        taken = (await db.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
        if taken is not None:
            raise AppError(
                "SSO_ACCOUNT_EXISTS",
                "Zu dieser E-Mail-Adresse gibt es bereits ein Konto. Melde dich mit deinem "
                "Passwort an und verknüpfe Discord im Profil.",
                409,
            )
        if not email_verified:
            raise AppError("DISCORD_EMAIL_UNVERIFIED", "Discord hat deine E-Mail-Adresse nicht verifiziert.", 400)

    if user is None:
        if not email:
            # `users.email` ist NOT NULL und unique. Ohne E-Mail kann kein
            # Account angelegt werden — der Nutzer soll sich normal registrieren
            # und Discord danach im Profil verknüpfen.
            raise AppError(
                "DISCORD_NO_EMAIL",
                "Dein Discord-Konto hat keine E-Mail-Adresse freigegeben. "
                "Bitte registriere dich normal und verknüpfe Discord im Profil.",
                400,
            )
        user = User(
            username=await _unique_username(db, display_name),
            email=email,
            # Kein nutzbares Passwort: der Login läuft über Discord. Der Wert
            # ist kein bcrypt-Hash und kann deshalb nie verifizieren.
            password_hash="discord-managed",
            global_role="user",
            discord_id=discord_id,
            discord_username=display_name[:64],
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)
        logger.info("Neuer User %s via Discord angelegt", user.id)
    else:
        user.discord_username = display_name[:64]

    if not user.is_active:
        raise UnauthorizedError("Benutzer ist deaktiviert")

    # Rollen aus allen gebundenen Discord-Servern übernehmen. Ein Fehler hier
    # darf den Login nicht verhindern — sonst sperrt ein Discord-Ausfall alle
    # Discord-Nutzer aus.
    try:
        sync_result = await discord_sync.sync_user(db, user)
        if sync_result.changed:
            logger.info(
                "Discord-Login User %s: %s Mitgliedschaft(en) angepasst",
                user.id, sync_result.changed,
            )
    except Exception as exc:
        logger.warning("Rollen-Sync beim Discord-Login von User %s fehlgeschlagen: %s", user.id, exc)

    from app.api.auth import complete_sso_login

    await log_activity(
        db, user.id, "user.login.discord", target_type="user", target_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    # Bei aktivem 2FA verlangt complete_sso_login erst den Code (/login?sso=totp).
    redirect = await complete_sso_login(user)
    redirect.delete_cookie(_SESSION_COOKIE, path="/")
    return redirect


async def _unique_username(db: AsyncSession, wanted: str) -> str:
    """Freien Benutzernamen finden — `users.username` ist unique."""
    base = "".join(c for c in wanted if c.isalnum() or c in "-_.")[:40] or "discord"
    candidate = base
    for suffix in range(0, 100):
        if suffix:
            candidate = f"{base}{suffix}"
        exists = (
            await db.execute(select(User.id).where(User.username == candidate))
        ).scalar_one_or_none()
        if exists is None:
            return candidate
    return f"{base}-{secrets.token_hex(4)}"


# ---------- Profil: verknüpfen / trennen ----------

@auth_router.get("/account", response_model=DiscordAccountOut)
async def discord_account(user: User = Depends(get_current_user)) -> DiscordAccountOut:
    return DiscordAccountOut(
        linked=bool(user.discord_id),
        discord_id=user.discord_id,
        discord_username=user.discord_username,
    )


@auth_router.get("/link")
async def discord_link_start(
    request: Request,
    user: User = Depends(get_current_user),
) -> RedirectResponse:
    """Discord an den bereits eingeloggten Account hängen."""
    if not settings.discord_login_enabled:
        raise AppError("DISCORD_NOT_CONFIGURED", "Discord-Login ist nicht konfiguriert", 400)

    session_id = request.cookies.get(_SESSION_COOKIE) or secrets.token_urlsafe(16)
    params = {
        "client_id": settings.discord_client_id,
        "response_type": "code",
        "scope": "identify email",
        "redirect_uri": _redirect_uri(_LOGIN_REDIRECT_PATH),
        # Der User steckt im State, damit der Callback die Verknüpfung dem
        # richtigen Account zuordnet, auch wenn die Discord-E-Mail eine andere
        # ist als die Panel-E-Mail.
        "state": _sign_state(session_id, "login", {"u": user.id}),
    }
    response = RedirectResponse(url=f"{discord_api.OAUTH_AUTHORIZE_URL}?{urlencode(params)}")
    _set_session_cookie(response, session_id)
    return response


@auth_router.delete("/link")
async def discord_unlink(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Verknüpfung lösen.

    Wer kein Passwort hat (Account per Discord entstanden), darf nicht trennen —
    sonst bleibt kein Anmeldeweg übrig.
    """
    if not user.discord_id:
        raise NotFoundError("Discord-Verknüpfung", user.id)
    if user.password_hash == "discord-managed" and not user.oidc_sub:
        raise ConflictError(
            "Dieser Account hat kein Passwort. Setze zuerst ein Passwort, "
            "sonst bleibt kein Anmeldeweg übrig."
        )

    user.discord_id = None
    user.discord_username = None
    await log_activity(db, user.id, "user.discord.unlink", target_type="user", target_id=user.id)
    await db.commit()
    return {"linked": False}


# ============================================================
# 2. Bot-Invite und Guild-Bindung (pro Org)
# ============================================================

async def _require_discord_perm(db: AsyncSession, user: User, org_id: int):
    """`org.discord` in dieser Org verlangen und den PermissionSet liefern.

    Der Rang des Aufrufers wird für den Anti-Eskalations-Guard beim Mapping
    gebraucht (siehe `put_mappings`).
    """
    return await check_permission_async(db, user, org_id, "org.discord")


async def _get_link(db: AsyncSession, org_id: int, link_id: int) -> OrgDiscordGuild:
    link = (
        await db.execute(
            select(OrgDiscordGuild).where(
                OrgDiscordGuild.id == link_id,
                OrgDiscordGuild.org_id == org_id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        raise NotFoundError("Discord-Bindung", link_id)
    return link


def _link_out(link: OrgDiscordGuild) -> GuildLinkOut:
    icon_url = (
        f"https://cdn.discordapp.com/icons/{link.guild_id}/{link.guild_icon}.png?size=64"
        if link.guild_icon
        else None
    )
    return GuildLinkOut(
        id=link.id,
        guild_id=link.guild_id,
        guild_name=link.guild_name,
        guild_icon_url=icon_url,
        sync_enabled=link.sync_enabled,
        last_sync_at=link.last_sync_at.isoformat() if link.last_sync_at else None,
        last_sync_error=link.last_sync_error,
        mappings=[
            RoleMappingOut(
                id=m.id,
                discord_role_id=m.discord_role_id,
                discord_role_name=m.discord_role_name,
                org_role_id=m.org_role_id,
                org_role_name=m.org_role.name if m.org_role else None,
                org_role_color=m.org_role.color if m.org_role else None,
                org_role_rank=m.org_role.rank if m.org_role else None,
            )
            for m in sorted(link.role_maps, key=lambda x: x.id)
        ],
    )


@org_router.get("/guilds", response_model=list[GuildLinkOut])
async def list_guild_links(
    org_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[GuildLinkOut]:
    """Alle an diese Org gebundenen Discord-Server samt Mappings."""
    await _require_discord_perm(db, user, org_id)
    links = (
        await db.execute(
            select(OrgDiscordGuild)
            .where(OrgDiscordGuild.org_id == org_id)
            .order_by(OrgDiscordGuild.id.asc())
        )
    ).scalars().all()
    return [_link_out(link) for link in links]


@org_router.get("/invite-url")
async def get_invite_url(
    org_id: int,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Invite-URL für den Panel-Bot, gebunden an diese Org.

    Die Org steckt im signierten State. Der Nutzer klickt die URL, wählt in
    Discord seinen Server, und Discord leitet mit der `guild_id` auf
    `/api/discord/bot-callback` zurück.
    """
    await _require_discord_perm(db, user, org_id)
    if not settings.discord_bot_enabled:
        raise AppError(
            "DISCORD_BOT_NOT_CONFIGURED",
            "Der Discord-Bot ist auf diesem Panel nicht konfiguriert",
            400,
        )

    session_id = request.cookies.get(_SESSION_COOKIE) or secrets.token_urlsafe(16)
    state = _sign_state(session_id, "bot", {"o": org_id, "u": user.id})
    url = discord_api.bot_invite_url(state, _redirect_uri(_BOT_REDIRECT_PATH))
    _set_session_cookie(response, session_id)
    return {"url": url}


@callback_router.get("/bot-callback")
async def bot_callback(
    request: Request,
    state: str = Query(...),
    guild_id: str | None = Query(None),
    code: str | None = Query(None),
    error: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Discord-Redirect nach dem Hinzufügen des Bots.

    Die `guild_id` ist ein unsignierter Query-Parameter: wer den Callback selbst
    aufruft, könnte jede Guild nennen, in der der Bot schon sitzt, und deren
    Rollen und Mitglieder lesen. Deshalb wird der mitgelieferte `code` gegen
    einen User-Token getauscht und geprüft, dass die handelnde Person in genau
    dieser Guild „Server verwalten“ hat.
    """
    session_id = request.cookies.get(_SESSION_COOKIE, "")
    payload = _verify_state(state, session_id, "bot") if session_id else None
    if payload is None:
        raise UnauthorizedError("Ungültiger oder abgelaufener state-Parameter")

    org_id = int(payload["o"])
    actor_id = int(payload["u"])

    if error or not guild_id:
        # Nutzer hat abgebrochen — zurück in die Einstellungen, keine Bindung.
        return RedirectResponse(url="/settings?discord=abgebrochen")

    # Der Aufrufer muss die Berechtigung noch haben (State ist 10 min gültig,
    # in der Zeit kann eine Rolle entzogen worden sein).
    actor = await db.get(User, actor_id)
    if actor is None or not actor.is_active:
        raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")
    await _require_discord_perm(db, actor, org_id)

    if not code:
        raise UnauthorizedError("Discord lieferte keinen Autorisierungs-Code")
    tokens = await discord_api.exchange_code(code, _redirect_uri(_BOT_REDIRECT_PATH))
    if not await discord_api.user_manages_guild(tokens["access_token"], guild_id):
        raise AppError(
            "DISCORD_GUILD_FORBIDDEN",
            "Du hast in diesem Discord-Server nicht die Berechtigung „Server verwalten“",
            403,
        )

    # Gegenprobe bei Discord: ist der Bot wirklich in diesem Server? Schützt
    # davor, dass ein manipulierter Redirect eine Bindung auf einen fremden
    # Server anlegt, in dem der Bot gar nicht ist.
    guild = await discord_api.get_guild(guild_id)
    if guild is None:
        raise AppError(
            "DISCORD_BOT_NOT_IN_GUILD",
            "Der Bot ist in diesem Discord-Server nicht erreichbar",
            400,
        )

    existing = (
        await db.execute(
            select(OrgDiscordGuild).where(
                OrgDiscordGuild.org_id == org_id,
                OrgDiscordGuild.guild_id == str(guild_id),
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        # Erneuter Invite desselben Servers: Metadaten auffrischen statt Fehler.
        existing.guild_name = (guild.get("name") or "")[:120] or None
        existing.guild_icon = guild.get("icon")
        existing.last_sync_error = None
        link_id = existing.id
    else:
        link = OrgDiscordGuild(
            org_id=org_id,
            guild_id=str(guild_id),
            guild_name=(guild.get("name") or "")[:120] or None,
            guild_icon=guild.get("icon"),
            connected_by=actor_id,
        )
        db.add(link)
        await db.flush()
        link_id = link.id

    await log_activity(
        db, actor_id, "org.discord.connect", target_type="org", target_id=org_id,
        org_id=org_id, target_name=guild.get("name"),
        details={"guild_id": str(guild_id), "link_id": link_id},
    )
    await db.commit()

    redirect = RedirectResponse(url="/settings?discord=verbunden")
    redirect.delete_cookie(_SESSION_COOKIE, path="/")
    return redirect


@org_router.patch("/guilds/{link_id}", response_model=GuildLinkOut)
async def update_guild_link(
    org_id: int,
    link_id: int,
    data: GuildLinkUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> GuildLinkOut:
    """Sync für eine Bindung an- oder abschalten (Mappings bleiben erhalten)."""
    await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)
    link.sync_enabled = data.sync_enabled
    await log_activity(
        db, user.id, "org.discord.toggle", target_type="org", target_id=org_id,
        org_id=org_id, details={"link_id": link_id, "sync_enabled": data.sync_enabled},
    )
    await db.commit()
    await db.refresh(link)
    return _link_out(link)


@org_router.delete("/guilds/{link_id}")
async def delete_guild_link(
    org_id: int,
    link_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Bindung lösen.

    Die Mappings verschwinden mit (CASCADE). Bereits vergebene
    Mitgliedschaften bleiben bestehen — ein Entbinden soll nicht unbemerkt
    Leute aus der Org werfen. Wer das will, entfernt die Mitglieder danach
    über die Mitgliederliste.
    """
    await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)
    guild_name = link.guild_name
    await db.delete(link)
    await log_activity(
        db, user.id, "org.discord.disconnect", target_type="org", target_id=org_id,
        org_id=org_id, target_name=guild_name, details={"link_id": link_id},
    )
    await db.commit()
    return {"deleted": True}


# ============================================================
# 3. Rollen-Mapping
# ============================================================

@org_router.get("/guilds/{link_id}/roles", response_model=list[DiscordRoleOut])
async def list_discord_roles(
    org_id: int,
    link_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DiscordRoleOut]:
    """Rollen des gebundenen Discord-Servers (Auswahl für das Mapping)."""
    await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)
    roles = await discord_api.get_guild_roles(link.guild_id)
    # Absteigend nach Discord-Position: wie in Discord selbst dargestellt.
    roles.sort(key=lambda r: r["position"], reverse=True)
    return [DiscordRoleOut(**r) for r in roles]


@org_router.put("/guilds/{link_id}/mappings", response_model=GuildLinkOut)
async def put_mappings(
    org_id: int,
    link_id: int,
    data: RoleMappingsIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> GuildLinkOut:
    """Mappings einer Bindung vollständig ersetzen.

    Zwei Schranken:

    - **Kein Mapping auf die Owner-Rolle.** Eine Discord-Rolle darf niemanden
      zum Org-Owner machen.
    - **Anti-Eskalation:** das Ziel muss einen niedrigeren Rang haben als die
      Rolle des Aufrufers. Ohne diese Prüfung könnte ein Admin eine
      Discord-Rolle auf eine höhere NP-Rolle mappen, sich diese Discord-Rolle
      geben und sich damit selbst hochstufen. Super-Admins (Rang 999) sind
      davon praktisch nicht betroffen.
    """
    perms = await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)

    # Zielrollen einsammeln und prüfen, dass sie zu dieser Org gehören.
    wanted_role_ids = {m.org_role_id for m in data.mappings}
    roles_by_id: dict[int, OrgRole] = {}
    if wanted_role_ids:
        rows = (
            await db.execute(
                select(OrgRole).where(
                    OrgRole.id.in_(wanted_role_ids),
                    OrgRole.org_id == org_id,
                )
            )
        ).scalars().all()
        roles_by_id = {r.id: r for r in rows}

    for mapping in data.mappings:
        role = roles_by_id.get(mapping.org_role_id)
        if role is None:
            raise NotFoundError("Org-Rolle", mapping.org_role_id)
        if role.slug == SYSTEM_ROLE_OWNER:
            raise AppError(
                "DISCORD_MAP_OWNER_FORBIDDEN",
                "Eine Discord-Rolle darf nicht auf die Owner-Rolle zeigen",
                400,
            )
        if role.rank >= perms.role_rank:
            raise AppError(
                "DISCORD_MAP_RANK_FORBIDDEN",
                f"Du darfst nicht auf die Rolle '{role.name}' mappen - "
                "sie ist mindestens so hoch wie deine eigene Rolle",
                403,
            )

    # Doppelte Discord-Rollen im Request abweisen (die DB hätte es auch
    # gemerkt, aber mit einer unverständlichen 1062-Meldung).
    seen: set[str] = set()
    for mapping in data.mappings:
        if mapping.discord_role_id in seen:
            raise ConflictError(
                f"Discord-Rolle {mapping.discord_role_id} ist mehrfach zugeordnet"
            )
        seen.add(mapping.discord_role_id)

    # Vollersatz: alte Zeilen weg, neue rein.
    for old in list(link.role_maps):
        await db.delete(old)
    await db.flush()

    for mapping in data.mappings:
        db.add(
            OrgDiscordRoleMap(
                guild_link_id=link.id,
                discord_role_id=mapping.discord_role_id,
                discord_role_name=(mapping.discord_role_name or "")[:120] or None,
                org_role_id=mapping.org_role_id,
            )
        )

    await log_activity(
        db, user.id, "org.discord.mappings", target_type="org", target_id=org_id,
        org_id=org_id, details={"link_id": link_id, "count": len(data.mappings)},
    )
    await db.commit()
    await db.refresh(link)
    return _link_out(link)


@org_router.get("/guilds/{link_id}/import-preview")
async def preview_member_import(
    org_id: int,
    link_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zeigt, was eine Übernahme der Discord-Mitglieder bewirken würde.

    Schreibt nichts. Läuft durch **denselben** Code wie die echte Übernahme
    (`dry_run=True`), damit die Vorschau nicht von der Wirkung abweichen kann.
    """
    await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)
    report = await discord_provision.provision(db, link, dry_run=True)
    # Sicherheitsnetz: der Dry-Run darf nichts geschrieben haben.
    await db.rollback()
    return report.as_dict()


@org_router.post("/guilds/{link_id}/import")
async def import_members(
    org_id: int,
    link_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Discord-Mitglieder mit gemappter Rolle ins Panel übernehmen.

    Legt für Personen ohne Panel-Account einen an (Platzhalter-E-Mail
    `discord-<id>@discord.invalid`, Anmeldung nur über Discord) und vergibt die
    gemappte Rolle. Idempotent; Obergrenze `MAX_PER_RUN` pro Aufruf.
    """
    await _require_discord_perm(db, user, org_id)
    link = await _get_link(db, org_id, link_id)

    report = await discord_provision.provision(db, link, dry_run=False)

    await log_activity(
        db, user.id, "org.discord.import", target_type="org", target_id=org_id,
        org_id=org_id, target_name=link.guild_name,
        details={
            "link_id": link_id,
            "created": report.count("create_account"),
            "memberships": report.count("add_membership"),
            "updated": report.count("update_membership"),
        },
    )
    await db.commit()
    return report.as_dict()


@org_router.post("/sync")
async def sync_now(
    org_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Eigene Mitgliedschaft in dieser Org sofort aus Discord neu ableiten.

    Bewusst nur für den eigenen Account: ein Sync über alle Mitglieder einer
    großen Org wären hunderte Discord-Aufrufe in einem HTTP-Request. Für die
    anderen greift der Sync bei deren nächstem Discord-Login.
    """
    await _require_discord_perm(db, user, org_id)
    if not user.discord_id:
        raise ConflictError("Dein Account ist nicht mit Discord verknüpft")

    result = await discord_sync.sync_user(db, user, only_org_id=org_id)
    await db.commit()
    return result.as_dict()
