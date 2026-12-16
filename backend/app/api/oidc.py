"""OIDC/SSO Endpoints für Authentik-Integration."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.errors import AppError, UnauthorizedError
from app.models.base import get_db
from app.models.user import User

router = APIRouter(prefix="/api/auth/oidc", tags=["SSO/OIDC"])

# OIDC Discovery Cache (unkritisch, weil nur lesender Endpunkt-Lookup)
_oidc_config: dict | None = None

# State-Lifetime: 10 Minuten zwischen Login-Redirect und Callback.
_STATE_TTL_SECONDS = 600


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(value: str) -> bytes:
    pad = (-len(value)) % 4
    return base64.urlsafe_b64decode(value + ("=" * pad))


def _sign_state(session_id: str, extra: dict | None = None) -> str:
    """Signierter State-Parameter (HMAC-SHA256, multi-worker-fähig).

    Format: <base64url(payload-json)>.<base64url(hmac)>
    Payload: {"n": nonce, "s": session_id, "t": iat} (+ `extra`, z. B. "u" für den Link-Flow)
    """
    payload = {
        "n": secrets.token_urlsafe(16),
        "s": session_id,
        "t": int(time.time()),
    }
    if extra:
        payload.update(extra)
    payload_b = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    sig = hmac.new(settings.secret_key.encode(), payload_b, hashlib.sha256).digest()
    return f"{_b64u_encode(payload_b)}.{_b64u_encode(sig)}"


def _verify_state(state: str, expected_session_id: str) -> dict | None:
    """Validiert Signatur, TTL und Session-ID-Bindung; liefert das Payload."""
    try:
        payload_b64, sig_b64 = state.split(".", 1)
    except ValueError:
        return None
    try:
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

    return payload if payload.get("s") == expected_session_id else None


def _redirect_uri() -> str:
    return f"https://{settings.nexus_domain}/api/auth/oidc/callback"


def _start(request: Request, config: dict, extra: dict | None = None) -> RedirectResponse:
    """Weiterleitung zum Provider mit signiertem State und Session-Cookie."""
    session_id = request.cookies.get("session_id") or secrets.token_urlsafe(16)
    params = {
        "client_id": settings.oidc_client_id,
        "response_type": "code",
        "scope": "openid profile email",
        "redirect_uri": _redirect_uri(),
        "state": _sign_state(session_id, extra),
    }
    response = RedirectResponse(url=f"{config['authorization_endpoint']}?{urlencode(params)}")
    response.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=_STATE_TTL_SECONDS,
    )
    return response


async def _get_oidc_config() -> dict:
    """OIDC Discovery-Dokument laden (gecacht)."""
    global _oidc_config
    if _oidc_config:
        return _oidc_config

    if not settings.oidc_discovery_url:
        raise AppError("OIDC_NOT_CONFIGURED", "OIDC ist nicht konfiguriert", 400)

    async with httpx.AsyncClient() as client:
        resp = await client.get(settings.oidc_discovery_url)
        resp.raise_for_status()
        _oidc_config = resp.json()
        return _oidc_config


@router.get("/status")
async def oidc_status() -> dict:
    """Ob der SSO-Knopf angeboten werden soll (ohne Auth, nur ein Boolean)."""
    return {"enabled": bool(settings.oidc_discovery_url and settings.oidc_client_id)}


@router.get("/login")
async def oidc_login(request: Request) -> RedirectResponse:
    """Redirect zum OIDC-Provider (Authentik) mit CSRF-Schutz via signiertem state.

    Die Session-ID aus dem Cookie (oder neu erzeugt) wird im signierten State
    gebunden, sodass ein abgefangener State allein nutzlos ist.
    """
    return _start(request, await _get_oidc_config())


@router.get("/link")
async def oidc_link_start(request: Request, user: User = Depends(get_current_user)) -> RedirectResponse:
    """SSO-Identität an den bereits eingeloggten Account hängen.

    Der einzige Weg, ein bestehendes Konto mit OIDC zu verknüpfen: automatisch
    über die E-Mail passiert das nicht mehr (Konto-Vorab-Übernahme).
    """
    return _start(request, await _get_oidc_config(), {"u": user.id})


@router.get("/callback")
async def oidc_callback(
    code: str = Query(...),
    state: str = Query(...),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """OIDC Callback — Token austauschen und Benutzer anlegen/verknüpfen."""
    session_id = request.cookies.get("session_id", "") if request else ""
    payload = _verify_state(state, session_id) if session_id else None
    if payload is None:
        raise UnauthorizedError("Ungültiger oder abgelaufener state-Parameter")

    config = await _get_oidc_config()

    # Authorization Code gegen Token tauschen
    async with httpx.AsyncClient() as client:
        token_resp = await client.post(
            config["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": settings.oidc_client_id,
                "client_secret": settings.oidc_client_secret,
                "redirect_uri": _redirect_uri(),
            },
        )
        if token_resp.status_code != 200:
            raise AppError("OIDC_TOKEN_ERROR", "Token-Austausch fehlgeschlagen", 400)
        tokens = token_resp.json()

        # Userinfo abrufen
        userinfo_resp = await client.get(
            config["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        if userinfo_resp.status_code != 200:
            raise AppError("OIDC_USERINFO_ERROR", "Benutzerinfo konnte nicht abgerufen werden", 400)
        userinfo = userinfo_resp.json()

    sub = userinfo.get("sub", "")
    email = userinfo.get("email", "")
    username = userinfo.get("preferred_username", email.split("@")[0])
    # S7 (2026-07-25): OIDC-Standard-Claim. Ohne diese Prüfung genügte es, beim
    # Provider eine Identität mit der E-Mail eines Panel-Admins anzulegen, um
    # beim ersten Login dessen Konto samt `global_role` zu übernehmen. Der
    # Discord-Pfad prüft das Pendant (`verified`) seit jeher — hier fehlte es.
    email_verified = bool(userinfo.get("email_verified"))

    if not sub:
        raise AppError("OIDC_NO_SUB", "Der Identitätsanbieter lieferte keine Benutzer-ID", 400)

    result = await db.execute(select(User).where(User.oidc_sub == sub))
    user = result.scalar_one_or_none()

    # Verknüpfungs-Flow (`/link`): die User-ID steckt im signierten State.
    link_user_id = payload.get("u")
    if link_user_id is not None:
        if user is not None and user.id != int(link_user_id):
            raise AppError("CONFLICT", "Diese SSO-Identität ist bereits mit einem anderen Konto verknüpft", 409)
        user = await db.get(User, int(link_user_id))
        if user is None or not user.is_active:
            raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")
        user.oidc_sub = sub
        await db.commit()
        return RedirectResponse(url="/profile")

    if user is None and email:
        # Keine automatische Verknüpfung über die E-Mail — die lokale Adresse
        # wird nie verifiziert; wer sie zuerst registriert, bekäme sonst das
        # Konto, in dem der echte Inhaber per SSO landet. Verknüpfen nur aus dem
        # eingeloggten Profil heraus (`/link`).
        taken = (await db.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
        if taken is not None:
            raise AppError(
                "SSO_ACCOUNT_EXISTS",
                "Zu dieser E-Mail-Adresse gibt es bereits ein Konto. Melde dich mit deinem "
                "Passwort an und verknüpfe SSO im Profil.",
                409,
            )
        if not email_verified:
            raise AppError(
                "OIDC_EMAIL_UNVERIFIED",
                "Der Identitätsanbieter hat die E-Mail-Adresse nicht als verifiziert gemeldet.",
                400,
            )

    if user is None:
        # Neuen Benutzer erstellen
        user = User(
            username=username,
            email=email,
            password_hash="oidc-managed",
            global_role="user",
            oidc_sub=sub,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)

    if not user.is_active:
        raise UnauthorizedError("Benutzer ist deaktiviert")
    await db.commit()

    # HttpOnly-Cookies statt Token in der URL (K7); bei aktivem 2FA verlangt
    # complete_sso_login erst den Code (/login?sso=totp).
    from app.api.auth import complete_sso_login

    return await complete_sso_login(user)
