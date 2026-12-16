"""JWT-Token-Erstellung und -Validierung, Passwort-Hashing.

D3: python-jose durch PyJWT ersetzt (aktiv gepflegt, weniger CVEs). passlib
durch direkten Zugriff auf `bcrypt` ersetzt (passlib gilt seit Jahren als
unmaintained). Hash-Format ($2b$…) bleibt kompatibel — alte Passworthashes
funktionieren weiter, ohne dass User etwas neu setzen müssen. JWT-Format
ist ebenfalls kompatibel; bestehende ausgestellte Tokens bleiben gültig
bis zu ihrem `exp`.
"""

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt as pyjwt
from jwt.exceptions import InvalidTokenError

from app.core.config import settings
from app.core.errors import UnauthorizedError
from app.models.base import get_async_session_factory
from app.models.user import User
from sqlalchemy import select

# Bcrypt-Kostenfaktor. Produktion: 12 (Empfehlung OWASP 2026).
# Tests: 4 (sonst dauert die Fixture-Erzeugung Sekunden pro Testfall).
_BCRYPT_ROUNDS = 4 if os.environ.get("NEXUS_TEST_MODE") == "1" else 12

# M1: Sentinel-Marker für aktiv widerrufene Tokens. Wird von
# `clear_current_token_hash` / `clear_refresh_token_hash` gesetzt, damit
# `verify_token_revoked` bzw. `dependencies.get_current_user` NICHT den
# "None → OK"-Pfad nehmen (bei dem der Access-Token bis zum natürlichen
# Ablauf weiter gültig wäre). Der Sentinel ist kein gültiger SHA256-Hex-
# String (64 hex chars) → matcht per hmac.compare_digest garantiert nie
# gegen einen echten Token-Hash.
_TOKEN_REVOKED_MARKER = "REVOKED"


def hash_password(password: str) -> str:
    """Passwort mit bcrypt hashen (D3: bcrypt-Modul direkt)."""
    salt = bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Passwort gegen Hash prüfen (D3: bcrypt-Modul direkt)."""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        # Ungültiges Hash-Format (z.B. leerer String) — als "passt nicht" behandeln.
        return False


def _password_hash_needs_rehash(hashed: str) -> bool:
    """Prüft, ob ein bcrypt-Hash mit den aktuellen `_BCRYPT_ROUNDS` konsistent ist.

    Bcrypt-Format: `$<version>$<cost>$<salt+hash>`. Wir vergleichen den `cost`
    aus dem Hash mit unserem konfigurierten Ziel. Wenn er kleiner ist (etwa
    das alte `$2b$04$…` aus Zeit vor K3), soll rehashed werden.
    """
    try:
        parts = hashed.split("$")
        # parts = ['', '2b', '04', 'saltXXXX…']  →  len == 4
        if len(parts) < 4:
            return True
        current_rounds = int(parts[2])
    except (ValueError, IndexError):
        return True
    return current_rounds < _BCRYPT_ROUNDS


def verify_and_update_password(plain: str, hashed: str) -> tuple[bool, str | None]:
    """Ersetzt `passlib.CryptContext.verify_and_update` (D3).

    Rückgabewert: `(ok, new_hash_or_None)`. `new_hash` ist gesetzt, wenn der
    alte Hash noch gültig ist, aber unter den heutigen Anforderungen (Cost-
    Faktor) neu berechnet werden sollte. Der Aufrufer speichert den neuen
    Hash dann in der DB und heilt damit A2 (Timing-Konstanz) für Legacy-User.
    """
    if not verify_password(plain, hashed):
        return False, None
    if _password_hash_needs_rehash(hashed):
        return True, hash_password(plain)
    return True, None


def create_access_token(user_id: int, extra_claims: dict | None = None) -> str:
    """JWT-Access-Token erstellen."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
        # Eindeutig je Ausstellung: zwei Tokens derselben Sekunde wären sonst
        # byte-gleich, und ein Passwortwechsel könnte die alte Sitzung nicht
        # von der neuen unterscheiden (Widerruf läuft über den Token-Hash).
        "jti": secrets.token_hex(8),
    }
    if extra_claims:
        payload.update(extra_claims)
    return pyjwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(user_id: int) -> str:
    """JWT-Refresh-Token erstellen (7 Tage gültig)."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "iat": now,
        "exp": now + timedelta(days=7),
        "jti": secrets.token_hex(8),
    }
    return pyjwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """JWT-Token dekodieren und validieren."""
    try:
        payload = pyjwt.decode(
            token, settings.secret_key, algorithms=[settings.jwt_algorithm]
        )
        if payload.get("sub") is None:
            raise UnauthorizedError("Ungültiger Token")
        return payload
    except InvalidTokenError as e:
        raise UnauthorizedError(f"Token-Fehler: {e}") from e


async def verify_token_revoked(token: str, user_id: int) -> bool:
    """Prüft ob ein Token widerrufen wurde.

    Returns True wenn Token OK, False wenn widerrufen.
    """
    try:
        payload = pyjwt.decode(
            token, settings.secret_key, algorithms=[settings.jwt_algorithm]
        )
        token_type = payload.get("type", "access")

        # get_async_session_factory() liefert die Factory, die erneut
        # aufgerufen werden muss, um eine Session zu bekommen. Vorher stand
        # hier `async with get_async_session_factory() as db:` — das schlägt
        # zur Laufzeit fehl (Factory ist selbst kein Context-Manager) und hat
        # dafür gesorgt, dass `verify_token_revoked` nie eine echte Prüfung
        # gemacht hat. Nur weil der bisherige Frontend-Client den Refresh-
        # Endpoint praktisch nie aufgerufen hat, blieb der Bug unentdeckt.
        factory = get_async_session_factory()
        async with factory() as db:
            result = await db.execute(
                select(User).where(User.id == user_id)
            )
            user = result.scalar_one_or_none()
            if not user:
                return False  # User existiert nicht -> Token ist widerrufen

            # Refresh-Tokens: Prüfe refresh_token_hash
            if token_type == "refresh":
                if not user.refresh_token_hash:
                    return True  # Kein Hash gesetzt -> Token ist OK
                token_hash = hashlib.sha256(token.encode()).hexdigest()
                return hmac.compare_digest(token_hash, user.refresh_token_hash)

            # Access-Tokens: Prüfe current_token_hash
            if not user.current_token_hash:
                return True  # Kein Hash gesetzt -> Token ist OK

            token_hash = hashlib.sha256(token.encode()).hexdigest()
            return hmac.compare_digest(token_hash, user.current_token_hash)

    except InvalidTokenError:
        raise UnauthorizedError("Ungültiger Token")


async def set_current_token_hash(user_id: int, token: str) -> None:
    """Setzt den current_token_hash für Access-Token-Revocation."""
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user:
            user.current_token_hash = hashlib.sha256(token.encode()).hexdigest()
            user.token_created_at = datetime.now(timezone.utc)
            await db.commit()


async def set_refresh_token_hash(user_id: int, token: str) -> None:
    """Setzt den refresh_token_hash für Refresh-Token-Revocation."""
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user:
            user.refresh_token_hash = hashlib.sha256(token.encode()).hexdigest()
            await db.commit()


async def clear_refresh_token_hash(user_id: int, *, revoke: bool = False) -> None:
    """Löscht bzw. widerruft den refresh_token_hash.

    `revoke=True` (Reuse-Detection M1 **und** Logout seit S3): Hash auf
    Sentinel, damit ein bereits ausgestellter Refresh-Token nicht bis zum
    natürlichen Ablauf im "kein Hash → OK"-Pfad gültig bleibt.

    `revoke=False`: Hash auf None. Das bedeutet ausdrücklich **nicht**
    "widerrufen" — `None` ist der Freifahrtschein-Zustand, in dem jeder
    signaturgültige Token akzeptiert wird. Nur benutzen, wenn genau das
    gewollt ist; für Logout war es ein Fehler (siehe api/auth.py::logout).
    """
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user:
            user.refresh_token_hash = _TOKEN_REVOKED_MARKER if revoke else None
            await db.commit()


async def clear_current_token_hash(user_id: int, *, revoke: bool = False) -> None:
    """Löscht bzw. widerruft den current_token_hash.

    Siehe `clear_refresh_token_hash` (gleiche Semantik, gleiche Falle bei
    `revoke=False`) — `revoke=True` setzt den Sentinel,
    damit `hmac.compare_digest` in dependencies.get_current_user gegen jeden
    tatsächlich ausgestellten Access-Token fehlschlägt und diese Session
    sofort verworfen wird.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(User).where(User.id == user_id)
        )
        user = result.scalar_one_or_none()
        if user:
            user.current_token_hash = _TOKEN_REVOKED_MARKER if revoke else None
            user.token_created_at = None
            await db.commit()
