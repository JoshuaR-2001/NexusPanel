"""Auth-Endpoints: Registrierung, Login, Profil, Impersonation."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote as _urlquote

import jwt as pyjwt
from fastapi import APIRouter, Cookie, Depends, Request, Response
from fastapi.responses import RedirectResponse
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    clear_current_token_hash,
    clear_refresh_token_hash,
    create_access_token,
    create_refresh_token,
    hash_password,
    set_current_token_hash,
    set_refresh_token_hash,
    verify_and_update_password,
    verify_password,
    verify_token_revoked,
)
from app.api.activity import log_activity
from app.core import totp
from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.errors import (
    AppError,
    ConflictError,
    PermissionDeniedError,
    UnauthorizedError,
)
from app.core.permissions import GlobalRole
from app.models.base import get_db
from app.models.org_role import OrgRole
from app.models.user import User
from app.schemas.user import TokenResponse, UserCreate, UserLogin, UserResponse
from app.services import login_guard, security_alerts

router = APIRouter(prefix="/api/auth", tags=["Auth"])

logger = logging.getLogger(__name__)


class LoginLockedError(AppError):
    """Konto (von dieser IP aus) oder IP ist wegen zu vieler Fehlversuche gesperrt.

    Eigener Code `LOGIN_LOCKED` statt `UNAUTHORIZED`, damit die Login-Seite die
    Restzeit anzeigen kann. Das ist **keine** Enumerationslücke: gesperrt wird
    die eingegebene Zeichenkette, nicht das Konto — ein erfundener Benutzername
    läuft nach denselben fünf Versuchen in dieselbe Meldung wie ein echter
    (siehe `services/login_guard`).

    Status 429 statt 401: es ist inhaltlich dieselbe Aussage wie beim
    Rate-Limit, und der Client soll den Versuch nicht als „falsches Passwort"
    behandeln.
    """

    def __init__(self, retry_after_minutes: int) -> None:
        super().__init__(
            code="LOGIN_LOCKED",
            message=(
                "Zu viele fehlgeschlagene Anmeldeversuche. "
                f"Bitte versuche es in {retry_after_minutes} Minuten erneut."
            ),
            status_code=429,
            details={"retry_after_minutes": retry_after_minutes},
        )


class TotpRequiredError(AppError):
    """Zugangsdaten stimmen, es fehlt noch der Code aus der Authenticator-App.

    Eigener Code `TOTP_REQUIRED`, damit die Anmeldemaske das Codefeld
    einblenden kann, statt eine Fehlermeldung zu zeigen.

    Dass diese Antwort verrät, dass Benutzername und Passwort korrekt waren,
    ist bei jedem zweistufigen Login so und hier hinnehmbar: wer sie sieht,
    kennt das Passwort bereits. Ein Fehlversuch wird dafür **nicht** gezählt —
    sonst liefe jede normale Anmeldung auf die Kontosperre zu.
    """

    def __init__(self) -> None:
        super().__init__(
            code="TOTP_REQUIRED",
            message="Bitte gib den Code aus deiner Authenticator-App ein.",
            status_code=401,
        )


async def _wait_account_delay(username: str) -> None:
    """Kontoweite Verzögerung abwarten — vor der Passwortprüfung (S11, I6).

    Gilt für jeden Versuch auf ein Konto, gegen das gerade viele Fehlversuche
    laufen, auch für den erfolgreichen: Wartete nur die Antwort auf einen
    Fehlversuch, bräche ein Angreifer nach der Laufzeit einer erfolgreichen
    Anmeldung ab und zahlte die Wartezeit nie. Der echte Inhaber wartet während
    eines Angriffs also bis zu zehn Sekunden. Erfundene Benutzernamen warten
    genauso wie echte; die Antwortzeit verrät nicht, ob es ein Konto gibt.

    Läuft vor dem ersten Zugriff der Request-Session auf die DB — die holt ihre
    Verbindung erst beim ersten `execute`. Das Warten belegt also keine
    Verbindung aus dem Pool; sonst legten ein paar parallele Anmeldungen das
    ganze Panel lahm.

    Ein Fehler beim Ermitteln beendet den Login nicht mit einem 500er — dann
    geht es eben ohne Wartezeit weiter.
    """
    try:
        delay = await login_guard.account_delay_seconds(username)
    except Exception:  # noqa: BLE001
        logger.exception("Kontoweite Verzögerung nicht ermittelbar")
        return
    if delay > 0:
        await asyncio.sleep(delay)


async def _record_failed_login(
    username: str,
    ip_address: str,
    user_agent: str | None,
    reason: str,
    user: User | None = None,
) -> None:
    """Fehlversuch protokollieren und bei neuer Konto+IP-Sperre warnen.

    Schluckt eigene Fehler: ein Ausfall der Protokollierung darf den Login-Pfad
    nicht mit einem 500er beenden — nach außen bliebe sonst unterscheidbar,
    welche Eingaben die Protokollierung überhaupt erreichen.
    """
    try:
        outcome = await login_guard.record_failure(
            username_raw=username,
            ip_address=ip_address,
            user_agent=user_agent,
            reason=reason,
            user_id=user.id if user is not None else None,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Protokollierung des Fehlversuchs fehlgeschlagen")
        return

    if not (outcome.newly_locked_account and outcome.lock is not None):
        return

    # Warnen kann man nur jemanden, den es gibt. Bei einem erfundenen
    # Benutzernamen greift die Sperre trotzdem — sie ist Teil der Härtung
    # gegen Enumeration.
    target = user
    if target is None:
        try:
            target = await login_guard.find_user_for_alert(
                login_guard.normalize_username(username)
            )
        except Exception:  # noqa: BLE001
            logger.exception("Konto für Sicherheitswarnung nicht auflösbar")
            return
    if target is None:
        return

    security_alerts.alert_account_locked(
        user=target,
        ip_address=ip_address,
        locked_until=outcome.lock.locked_until,
        minutes=outcome.lock.retry_after_minutes,
        failure_count=outcome.account_ip_failures,
    )


# Cookie-Namen (K7). HttpOnly-Cookies für Access- und Refresh-Token, plus ein
# JS-lesbarer Metadaten-Cookie mit User-ID/Rolle für UI-Gating (nicht sicherheits-
# relevant — Backend prüft ohnehin immer serverseitig).
_ACCESS_COOKIE = "nx_access"
_REFRESH_COOKIE = "nx_refresh"
_USER_COOKIE = "nx_user"

# Cookie-TTLs müssen mit den JWT-Ablaufzeiten synchron laufen.
_ACCESS_TTL_SEC = settings.jwt_expire_minutes * 60
_REFRESH_TTL_SEC = 7 * 24 * 3600  # muss zu create_refresh_token passen

# Dummy-Hash gegen User-Enumeration via Timing (A2). Wird beim ersten
# fehlgeschlagenen Login gegen einen nicht existenten User verifiziert, damit
# die bcrypt-Kosten identisch zu einem echten Login sind. Lazy initialisiert,
# um den Modul-Import nicht mit einer bcrypt-Runde zu blockieren.
_DUMMY_PASSWORD_HASH: str | None = None


def _get_dummy_hash() -> str:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing-normalization")
    return _DUMMY_PASSWORD_HASH


def _set_auth_cookies(
    response: Response,
    access_token: str,
    refresh_token: str,
    user: User,
) -> None:
    """Setzt Access-, Refresh- und User-Metadaten-Cookie (K7)."""
    response.set_cookie(
        key=_ACCESS_COOKIE,
        value=access_token,
        max_age=_ACCESS_TTL_SEC,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )
    # Refresh-Cookie scoped auf /api/auth — reduziert Angriffsfläche, wird nur
    # zum Refresh und Logout mitgeschickt.
    response.set_cookie(
        key=_REFRESH_COOKIE,
        value=refresh_token,
        max_age=_REFRESH_TTL_SEC,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/api/auth",
    )
    # Non-HttpOnly Metadaten für UI (User-ID, Rolle, Username). Enthält KEIN
    # Secret — Backend prüft alle Berechtigungen weiterhin serverseitig.
    user_meta = json.dumps({
        "id": user.id,
        "username": user.username,
        "role": user.global_role,
    }, separators=(",", ":"))
    response.set_cookie(
        key=_USER_COOKIE,
        value=_urlquote(user_meta),
        max_age=_ACCESS_TTL_SEC,
        httponly=False,
        secure=True,
        samesite="strict",
        path="/",
    )


async def issue_session(response: Response, user: User) -> dict:
    """Access- und Refresh-Token ausstellen, Hashes speichern, Cookies setzen.

    Es gibt je Nutzer genau eine gültige Sitzung (current_token_hash): jede neue
    Sitzung macht alle vorherigen ungültig.
    """
    access_token = create_access_token(user.id, extra_claims={"role": user.global_role})
    refresh_token = create_refresh_token(user.id)
    await set_current_token_hash(user.id, access_token)
    await set_refresh_token_hash(user.id, refresh_token)
    _set_auth_cookies(response, access_token, refresh_token, user)
    return {"access_token": access_token, "refresh_token": refresh_token, "token_type": "bearer"}


# --- Zweiter Faktor nach SSO -------------------------------------------------
#
# Discord und OIDC prüfen nur die Identität beim Anbieter. Ein Konto mit 2FA
# soll aber auf jedem Anmeldeweg den Code verlangen — sonst umgeht ein
# übernommenes Discord-/IdP-Konto den zweiten Faktor. Der SSO-Callback stellt
# dafür ein kurzlebiges Zwischen-Token aus (Cookie, nur für /sso/totp gültig);
# erst der richtige Code liefert die normale Sitzung.
_SSO_TOTP_COOKIE = "nx_sso_totp"
_SSO_TOTP_TTL_SEC = 5 * 60
_SSO_TOTP_TYPE = "sso_totp"


class SsoTotpRequest(BaseModel):
    totp_code: str


async def complete_sso_login(user: User, redirect_url: str = "/") -> RedirectResponse:
    """SSO-Callback abschließen: Sitzung ausstellen — oder bei aktivem 2FA erst den Code verlangen."""
    if user.totp_enabled and user.totp_secret:
        redirect = RedirectResponse(url="/login?sso=totp")
        pending = pyjwt.encode(
            {
                "sub": str(user.id),
                "type": _SSO_TOTP_TYPE,
                "exp": datetime.now(timezone.utc) + timedelta(seconds=_SSO_TOTP_TTL_SEC),
            },
            settings.secret_key,
            algorithm=settings.jwt_algorithm,
        )
        redirect.set_cookie(
            key=_SSO_TOTP_COOKIE, value=pending, max_age=_SSO_TOTP_TTL_SEC,
            httponly=True, secure=True, samesite="strict", path="/api/auth/sso",
        )
        return redirect

    redirect = RedirectResponse(url=redirect_url)
    await issue_session(redirect, user)
    return redirect


@router.post("/sso/totp", response_model=TokenResponse)
async def sso_totp(
    data: SsoTotpRequest,
    request: Request,
    response: Response,
    nx_sso_totp: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Zweiter Faktor nach einer SSO-Anmeldung (Discord/OIDC)."""
    if not nx_sso_totp:
        raise UnauthorizedError("Keine offene SSO-Anmeldung")
    try:
        payload = pyjwt.decode(nx_sso_totp, settings.secret_key, algorithms=[settings.jwt_algorithm])
    except InvalidTokenError:
        raise UnauthorizedError("SSO-Anmeldung abgelaufen — bitte erneut anmelden")
    if payload.get("type") != _SSO_TOTP_TYPE:
        raise UnauthorizedError("Ungültiges Token")
    user = await db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")

    ip_address = _request_ip(request)
    user_agent = request.headers.get("user-agent")
    active_lock = await login_guard.check_lockout(user.username, ip_address)
    if active_lock is not None:
        raise LoginLockedError(active_lock.retry_after_minutes)
    if not (user.totp_enabled and user.totp_secret) or not totp.consume_code(user.id, user.totp_secret, data.totp_code):
        await _record_failed_login(user.username, ip_address, user_agent, login_guard.REASON_BAD_TOTP, user=user)
        raise UnauthorizedError("Der Code stimmt nicht oder wurde bereits verwendet.")

    response.delete_cookie(_SSO_TOTP_COOKIE, path="/api/auth/sso")
    await log_activity(db, user.id, "user.login.sso", target_type="user", target_id=user.id, ip_address=ip_address)
    await db.commit()
    return await issue_session(response, user)


def _clear_auth_cookies(response: Response) -> None:
    """Löscht alle Auth-Cookies (K7)."""
    response.delete_cookie(_ACCESS_COOKIE, path="/")
    response.delete_cookie(_REFRESH_COOKIE, path="/api/auth")
    response.delete_cookie(_USER_COOKIE, path="/")
    # D2: Impersonation-Cookie beim Logout ebenfalls verwerfen.
    response.delete_cookie(_IMPERSONATE_COOKIE, path="/")


# --- Impersonation (D2) ---------------------------------------------------
#
# Bis zur Umstellung wurde die Impersonation ausschließlich vom Client
# gesteuert: `X-Impersonate-Role: <role_id>` als Request-Header, aus dem
# `sessionStorage` gelesen. Damit lag die einzige Kontrolle beim Browser —
# es gab kein Server-Timeout, kein Audit, keine Möglichkeit zentral zu
# beenden, und wer den `nx_access`-Cookie stiehlt, kann in beliebiger Rolle
# lesen. Jetzt: ein server-signierter HttpOnly-Cookie mit fester Laufzeit
# und expliziten Start/Stop-Endpoints, die per Audit-Log erfasst werden.
_IMPERSONATE_COOKIE = "nx_impersonate"
_IMPERSONATE_TTL_SEC = 30 * 60  # 30 Minuten, danach automatisch verfallen


def _sign_impersonate(role_id: int, org_id: int, exp: int) -> str:
    """HMAC-SHA256-signiertes Payload für den Impersonation-Cookie.

    Format: `base64url(json).base64url(hmac)`. HMAC-Key ist `settings.secret_key`.
    Payload enthält Role-ID, Org-ID und Ablaufzeitstempel — damit kann der
    Server ohne DB-Roundtrip validieren und der Client kann nichts fälschen.
    """
    payload = json.dumps({"role_id": role_id, "org_id": org_id, "exp": exp}, separators=(",", ":"))
    payload_b = payload.encode("utf-8")
    sig = hmac.new(
        settings.secret_key.encode("utf-8"), payload_b, hashlib.sha256
    ).digest()
    b64_payload = base64.urlsafe_b64encode(payload_b).rstrip(b"=").decode("ascii")
    b64_sig = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"{b64_payload}.{b64_sig}"


def _verify_impersonate(cookie_value: str) -> dict | None:
    """Verifiziert Signatur und Ablauf. Liefert `{role_id, org_id, exp}` oder None."""
    try:
        b64_payload, b64_sig = cookie_value.split(".", 1)
        pad = "=" * (-len(b64_payload) % 4)
        payload_b = base64.urlsafe_b64decode(b64_payload + pad)
        pad = "=" * (-len(b64_sig) % 4)
        sig = base64.urlsafe_b64decode(b64_sig + pad)
    except (ValueError, base64.binascii.Error):
        return None
    expected = hmac.new(
        settings.secret_key.encode("utf-8"), payload_b, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        data = json.loads(payload_b.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    exp = data.get("exp")
    role_id = data.get("role_id")
    org_id = data.get("org_id")
    if not isinstance(exp, int) or not isinstance(role_id, int) or not isinstance(org_id, int):
        return None
    if exp < int(time.time()):
        return None  # abgelaufen
    return {"role_id": role_id, "org_id": org_id, "exp": exp}


class ImpersonateStart(BaseModel):
    role_id: int
    org_id: int


@router.post("/impersonate")
async def impersonate_start(
    data: ImpersonateStart,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Impersonation starten (nur Super-Admin, TTL 30 min).

    Setzt den signierten HttpOnly-Cookie `nx_impersonate`. Prüft, dass die
    Rolle in der angegebenen Org existiert — sonst gäbe es eine Angriffs-
    fläche via mismatching role_id/org_id.
    """
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super-Admin darf impersonieren")

    role_result = await db.execute(
        select(OrgRole).where(OrgRole.id == data.role_id, OrgRole.org_id == data.org_id)
    )
    if role_result.scalar_one_or_none() is None:
        raise PermissionDeniedError("Rolle existiert nicht in dieser Organisation")

    exp = int(time.time()) + _IMPERSONATE_TTL_SEC
    cookie_value = _sign_impersonate(data.role_id, data.org_id, exp)
    response.set_cookie(
        key=_IMPERSONATE_COOKIE,
        value=cookie_value,
        max_age=_IMPERSONATE_TTL_SEC,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/",
    )

    await log_activity(
        db=db,
        user_id=user.id,
        action="impersonate.start",
        target_type="org_role",
        target_id=data.role_id,
        org_id=data.org_id,
        details={"ttl_sec": _IMPERSONATE_TTL_SEC, "expires_at": exp},
        ip_address=request.client.host if request.client else None,
    )
    return {"role_id": data.role_id, "org_id": data.org_id, "expires_at": exp}


@router.delete("/impersonate")
async def impersonate_stop(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Impersonation beenden (nur Super-Admin)."""
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super-Admin darf impersonieren")
    response.delete_cookie(_IMPERSONATE_COOKIE, path="/")
    await log_activity(
        db=db,
        user_id=user.id,
        action="impersonate.stop",
        ip_address=request.client.host if request.client else None,
    )
    return {"stopped": True}


@router.post("/register", response_model=UserResponse, status_code=201)
async def register(data: UserCreate, db: AsyncSession = Depends(get_db)) -> User:
    """Neuen Benutzer registrieren.

    A2: Bei Konflikt wird bewusst eine generische Meldung zurückgegeben
    ("Registrierung fehlgeschlagen"), die weder Username noch E-Mail als
    Ursache verrät. Ohne E-Mail-Verifikation lässt sich die Enumeration
    über den Statuscode nicht vollständig verhindern; die einheitliche
    Meldung erschwert automatisiertes Sammeln aber deutlich.

    S5 (2026-07-25): per `ALLOW_REGISTRATION=false` abschaltbar. Die
    Mindestlänge des Passworts erzwingt das Schema (`UserCreate`).
    """
    if not settings.allow_registration:
        raise AppError(
            "REGISTRATION_DISABLED",
            "Die Selbstregistrierung ist deaktiviert. Wende dich an einen "
            "Administrator, um eine Einladung zu erhalten.",
            403,
        )

    # Prüfe ob Username/Email bereits existiert
    existing = await db.execute(
        select(User).where((User.username == data.username) | (User.email == data.email))
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("Registrierung fehlgeschlagen")

    user = User(
        username=data.username,
        email=data.email,
        password_hash=await asyncio.to_thread(hash_password, data.password),
        global_role="user",
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)
    return user


def _request_ip(request: Request) -> str:
    """Echte Client-IP hinter vertrauenswürdigen Reverse-Proxys (H3).

    Nutzt dieselbe Logik wie der Rate-Limiter (`middleware/rate_limit._client_ip`):
    nur die vom eigenen Proxy angehängten, rechten XFF-Einträge sind
    vertrauenswürdig. Verhindert IP-Spoofing zur Umgehung der Login-Sperre und
    den gezielten Aussperr-DoS über einen gefälschten `X-Forwarded-For`.
    """
    from app.middleware.rate_limit import _client_ip
    return _client_ip(request)


@router.post("/login", response_model=TokenResponse)
async def login(
    data: UserLogin,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Benutzer anmelden, HttpOnly-Auth-Cookies setzen (K7).

    Aus Kompatibilitätsgründen enthält die Response weiterhin `access_token`
    und `refresh_token` im Body — der Frontend-Client nutzt sie nicht mehr,
    aber Non-Browser-Clients (CLI, Tests) können sie weiterverwenden.

    Brute-Force-Schutz (2026-07-25): jeder Fehlversuch wird protokolliert; nach
    `login_max_failures` Versuchen greift eine progressive Sperre — seit S11 je
    Konto und IP. Kontoweit wird nicht gesperrt, sondern verzögert: ab der
    Schwelle wartet jeder Versuch vor der Passwortprüfung (`_wait_account_delay`).
    Details in `services/login_guard.py`.
    """
    ip_address = _request_ip(request)
    user_agent = request.headers.get("user-agent")

    # Sperre zuerst prüfen — vor jeder Passwortprüfung. Das spart einen
    # bcrypt-Durchlauf und macht die Sperre wirksam, statt sie nur zu zählen.
    active_lock = await login_guard.check_lockout(data.username, ip_address)
    if active_lock is not None:
        await login_guard.record_failure(
            username_raw=data.username,
            ip_address=ip_address,
            user_agent=user_agent,
            reason=login_guard.REASON_LOCKED,
        )
        raise LoginLockedError(active_lock.retry_after_minutes)

    # Kontoweite Verzögerung: nach der Sperrprüfung (gesperrte Versuche warten
    # nicht) und vor dem ersten `db.execute` (keine Pool-Verbindung beim Warten).
    await _wait_account_delay(data.username)

    result = await db.execute(select(User).where(User.username == data.username))
    user = result.scalar_one_or_none()

    # A2: Bei nicht existentem User trotzdem gegen einen Dummy-Hash prüfen,
    # damit die Response-Zeit unabhängig davon konstant ist, ob der Username
    # existiert. Verhindert User-Enumeration über Timing-Analyse.
    if user is None:
        # D3: direkter bcrypt-Call statt passlib.
        # bcrypt im Thread: hält sonst den Event-Loop ~270 ms an.
        await asyncio.to_thread(lambda: verify_password(data.password, _get_dummy_hash()))
        await _record_failed_login(
            data.username, ip_address, user_agent, login_guard.REASON_UNKNOWN_USER
        )
        raise UnauthorizedError("Ungültiger Benutzername oder Passwort")

    # verify_and_update: prüft Passwort und liefert bei veraltetem Hash-Schema
    # (z.B. bcrypt rounds=4 aus Zeit vor K3) einen frischen Hash zurück, den
    # wir dann persistieren. Dadurch wird A2 (Timing-Konstanz) für User mit
    # Legacy-Hash beim nächsten erfolgreichen Login geheilt. Seit D3 nutzt
    # die Funktion `bcrypt` direkt, ohne passlib-Wrapper.
    ok, new_hash = await asyncio.to_thread(
        verify_and_update_password, data.password, user.password_hash
    )
    if not ok:
        await _record_failed_login(
            data.username,
            ip_address,
            user_agent,
            login_guard.REASON_BAD_PASSWORD,
            user=user,
        )
        raise UnauthorizedError("Ungültiger Benutzername oder Passwort")
    if new_hash:
        # Wichtig: Rehash direkt committen, BEVOR die eigenen Sessions in
        # set_current_token_hash / set_refresh_token_hash den User-Row
        # sperren. Sonst kollidieren die Row-Locks (Lock wait timeout).
        user.password_hash = new_hash
        await db.commit()

    if not user.is_active:
        # Bewusst gleiche Fehlermeldung wie bei falschem Passwort — verrät
        # nicht, dass der Account existiert aber deaktiviert ist.
        await _record_failed_login(
            data.username,
            ip_address,
            user_agent,
            login_guard.REASON_INACTIVE,
            user=user,
        )
        raise UnauthorizedError("Ungültiger Benutzername oder Passwort")

    # Zweiter Faktor — erst nach Passwort und Kontostatus, damit ein Angreifer
    # ohne gültiges Passwort gar nicht bis hierher kommt und keine Codes
    # durchprobieren kann.
    if user.totp_enabled and user.totp_secret:
        if not data.totp_code:
            raise TotpRequiredError()
        # consume_code verbraucht den Code: derselbe Code funktioniert kein
        # zweites Mal, auch nicht innerhalb seiner 30 Sekunden.
        if not totp.consume_code(user.id, user.totp_secret, data.totp_code):
            await _record_failed_login(
                data.username,
                ip_address,
                user_agent,
                login_guard.REASON_BAD_TOTP,
                user=user,
            )
            # Der Hinweis auf die Einmaligkeit ist wichtig: direkt nach dem
            # Aktivieren zeigt die App noch den Code, der dabei verbraucht
            # wurde — ohne Erklärung wirkt das wie ein Defekt.
            raise UnauthorizedError(
                "Der Code stimmt nicht oder wurde bereits verwendet. "
                "Warte auf den nächsten Code in deiner App."
            )

    # Erfolg: Zähler und Konto+IP-Sperre zurücksetzen, Fehlversuche seit dem
    # letzten Login melden.
    try:
        failures_since = await login_guard.record_success(
            username_raw=data.username,
            ip_address=ip_address,
            user_agent=user_agent,
            user_id=user.id,
        )
        security_alerts.notify_failed_attempts_since_login(user, failures_since)
    except Exception:  # noqa: BLE001
        # Ein erfolgreicher Login darf nie an der Protokollierung scheitern.
        logger.exception("Protokollierung der erfolgreichen Anmeldung fehlgeschlagen")

    access_token = create_access_token(
        user.id, extra_claims={"role": user.global_role}
    )
    refresh_token = create_refresh_token(user.id)

    # Token-Hashes speichern für Revocation
    await set_current_token_hash(user.id, access_token)
    await set_refresh_token_hash(user.id, refresh_token)

    _set_auth_cookies(response, access_token, refresh_token, user)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@router.post("/refresh")
async def refresh(
    request: Request,
    response: Response,
    nx_refresh: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Refresh Token nutzen für neues Access Token.

    Rangfolge (K7): Cookie `nx_refresh` bevorzugt, Bearer-Header als Fallback.
    """
    from app.core.auth import decode_access_token

    refresh_token: str | None = None
    if nx_refresh:
        refresh_token = nx_refresh
    else:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            refresh_token = auth_header[7:]

    if not refresh_token:
        raise UnauthorizedError("Refresh-Token fehlt")

    try:
        payload = decode_access_token(refresh_token)
        if payload.get("type") != "refresh":
            raise UnauthorizedError("Ungültiger Token-Typ")

        user_id = int(payload["sub"])
        user = await get_user_by_id(user_id, db)

        if user is None:
            raise UnauthorizedError("Benutzer nicht gefunden")

        if not user.is_active:
            raise UnauthorizedError("Konto ist deaktiviert")

        # Prüfen ob Refresh-Token widerrufen wurde.
        # M1: Refresh-Token-Rotation läuft schon (weiter unten wird ein
        # neuer Refresh mit neuem Hash gespeichert, der alte damit invalide).
        # Was hier neu dazukommt: **Reuse-Detection**. Wenn ein Refresh-Token
        # ankommt, der NICHT dem aktuell gespeicherten Hash entspricht, aber
        # signaturmäßig gültig ist, ist das ein starkes Indiz für einen
        # gestohlenen alten Refresh-Token. In dem Fall werden ALLE Tokens
        # des Users widerrufen — der legitime User muss sich neu einloggen,
        # aber ein Angreifer kann die Session nicht weiter nutzen.
        if not await verify_token_revoked(refresh_token, user_id):
            # M1: revoke=True setzt Sentinel-Hashes, damit auch der zuvor
            # ausgestellte Access-Token nicht bis zum Ablauf weiter gültig
            # bleibt (er würde sonst gegen None matchen und im "kein Hash
            # → OK"-Pfad landen).
            await clear_current_token_hash(user.id, revoke=True)
            await clear_refresh_token_hash(user.id, revoke=True)
            _clear_auth_cookies(response)
            raise UnauthorizedError(
                "Refresh-Token wurde bereits verwendet oder widerrufen. "
                "Alle Sessions wurden zur Sicherheit beendet."
            )

        new_access_token = create_access_token(
            user.id, extra_claims={"role": user.global_role}
        )
        await set_current_token_hash(user.id, new_access_token)

        # Neuen Refresh-Token erstellen und Hash speichern
        new_refresh_token = create_refresh_token(user.id)
        await set_refresh_token_hash(user.id, new_refresh_token)

        _set_auth_cookies(response, new_access_token, new_refresh_token, user)

        return {
            "access_token": new_access_token,
            "refresh_token": new_refresh_token,
            "token_type": "bearer",
        }
    except UnauthorizedError:
        raise
    except Exception:
        raise UnauthorizedError("Ungültiger Refresh Token")


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
) -> dict:
    """Benutzer abmelden und Token widerrufen.

    S3 (2026-07-25): `revoke=True` ist hier zwingend. Mit dem vorherigen
    `revoke=False` wurden die Hashes auf `None` gesetzt — und genau bei
    `None` überspringt `dependencies.get_current_user` die Revocation-
    Prüfung (`if user.current_token_hash:`). Der gerade abgemeldete
    Access-Token blieb damit bis zu seinem `exp` (24 h) gültig; ein
    abgegriffener Token liess sich durch Abmelden nicht entwerten. Mit dem
    Sentinel `REVOKED` schlägt der `compare_digest`-Vergleich gegen jeden
    ausgestellten Token fehl.

    Der nächste Login überschreibt die Sentinels ohnehin
    (`set_current_token_hash` / `set_refresh_token_hash`) — es entsteht
    kein Konflikt.
    """
    # Beide Token-Hashes aktiv widerrufen (Access + Refresh)
    await clear_current_token_hash(user.id, revoke=True)
    await clear_refresh_token_hash(user.id, revoke=True)

    _clear_auth_cookies(response)

    return {"msg": "Logged out"}


async def get_user_by_id(user_id: int, db: AsyncSession | None = None) -> User | None:
    """UserById aus DB holen."""
    if db is None:
        async with get_db() as session:
            result = await session.execute(select(User).where(User.id == user_id))
            return result.scalar_one_or_none()
    result = await db.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)) -> User:
    """Profil des aktuell angemeldeten Benutzers."""
    return user
