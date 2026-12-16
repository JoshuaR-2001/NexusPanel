"""Eingeschränkte API-Schlüssel: Erzeugen, Prüfen, Durchsetzen.

Sicherheitsmodell (Details und Begründung in docs/API_KEYS.md):

1. **Endpunkt-Allowlist.** Ein Schlüssel funktioniert nur an Endpunkten, die
   ausdrücklich mit `@api_key_access(scope)` markiert sind. Alles andere
   (Profil, Admin, Rollen, Schlüsselverwaltung selbst, …) lehnt die
   Auth-Abhängigkeit ab — neue Endpunkte sind damit standardmäßig gesperrt.
2. **Scope.** Der Scope des Endpunkts muss im Schlüssel stehen.
3. **Org-Bindung.** Die `org_id` des Requests (Pfad oder Query) muss an den
   Schlüssel gebunden sein. Leere Bindung = keine Org.
4. **Schnittmenge.** `resolve_permissions` beschneidet die Rechte des
   Besitzers auf die Permissions der Scopes — auch beim Super-Admin, der für
   Schlüssel keinen Bypass hat.
5. **Nie:** DELETE-Requests und die Permissions in `NEVER_GRANTED`
   (u. a. `server.delete`) gibt es mit einem Schlüssel unter keinen Umständen.

Dieses Modul importiert bewusst nichts aus `core.permissions` (die Richtung
ist umgekehrt), sonst entstünde ein Import-Zyklus.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal, TypeVar

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PermissionDeniedError, UnauthorizedError
from app.models.api_key import ApiKey
from app.models.user import User

KEY_PREFIX = "nxp_"
# `nxp_` + 8 Zeichen: so viel bleibt sichtbar (Liste, Activity-Log).
VISIBLE_PREFIX_LENGTH = len(KEY_PREFIX) + 8
_SECRET_LENGTH = 40
_ALPHABET = string.ascii_letters + string.digits

# Höchstens so viele aktive Schlüssel je Nutzer — gegen versehentliches
# Fluten (Skript in Schleife), nicht als Sicherheitsgrenze gedacht.
MAX_ACTIVE_KEYS_PER_USER = 20
MAX_EXPIRES_IN_DAYS = 3650

# Last-Used wird höchstens einmal pro Minute geschrieben, sonst bekäme jeder
# Request eines Agenten einen UPDATE.
_LAST_USED_GRANULARITY = timedelta(minutes=1)

Scope = Literal["lesen", "aktionen", "erstellen", "rcon", "backup"]

# Scope → Permissions, die ein Schlüssel mit diesem Scope höchstens ausüben
# kann. `server.edit` steht nur wegen `recreate` in `aktionen`; das Bearbeiten
# selbst (PUT) und der Transfer sind für Schlüssel nicht freigegeben.
SCOPE_PERMISSIONS: dict[str, frozenset[str]] = {
    # org.settings.view: das Aktivitätsprotokoll (GET /api/activity?org_id=) verlangt es
    # seit den Sicherheits-Fixes; Lese-Schlüssel sollen es weiter abrufen dürfen.
    "lesen": frozenset({"server.view", "server.logs", "template.view", "org.settings.view"}),
    "aktionen": frozenset({"server.start", "server.stop", "server.restart", "server.edit"}),
    "erstellen": frozenset({"server.create"}),
    "rcon": frozenset({"server.console"}),
    # Nur Backups auflisten, Kontingent lesen und neue erstellen. Wiederherstellen
    # und Löschen sind nicht markiert und damit für Schlüssel gesperrt. Die
    # Listen-Endpunkte prüfen zusätzlich `server.view` (also Scope `lesen`).
    "backup": frozenset({"server.backups"}),
}

# Permissions, die über einen Schlüssel nie wirksam werden — selbst wenn
# jemand später einen Scope erweitert.
NEVER_GRANTED: frozenset[str] = frozenset({
    "server.delete",
    "org.delete",
    "org.transfer",
    "role.create",
    "role.edit",
    "role.delete",
    "role.assign",
    "member.invite",
    "member.remove",
    "billing.manage",
})

# Präfix des Schlüssels, der den laufenden Request authentifiziert hat — für
# das Activity-Log (`api.activity.log_activity`). Wird von `get_current_user`
# bei jedem Request neu gesetzt.
current_api_key_prefix: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_api_key_prefix", default=None
)


@dataclass(frozen=True)
class ApiKeyContext:
    """Einschränkung eines per Schlüssel authentifizierten Requests.

    Hängt als `user.api_key_context` am User-Objekt dieses Requests und wird
    von `core.permissions.resolve_permissions` ausgewertet.
    """

    key_id: int
    prefix: str
    scopes: frozenset[str]
    org_ids: frozenset[int]

    def allowed_permissions(self) -> frozenset[str]:
        erlaubt: set[str] = set()
        for scope in self.scopes:
            erlaubt |= SCOPE_PERMISSIONS.get(scope, frozenset())
        return frozenset(erlaubt - NEVER_GRANTED)


# ---------------------------------------------------------------------------
# Endpunkt-Freigabe
# ---------------------------------------------------------------------------

_F = TypeVar("_F", bound=Callable)

OrgSource = Literal["path", "query", "none"]


@dataclass(frozen=True)
class EndpointRule:
    scope: str | None  # None: jeder gültige Schlüssel (nur /api/api-keys/current)
    org: OrgSource


def api_key_access(scope: Scope | None, *, org: OrgSource = "path") -> Callable[[_F], _F]:
    """Gibt einen Endpunkt für API-Schlüssel frei.

    Unter `@router.get(...)` setzen (also vor der Registrierung anwenden):

        @router.get("/{server_id}/stats")
        @api_key_access("lesen")
        async def server_stats(...): ...

    `org="path"`: `org_id` kommt aus dem Pfad. `org="query"`: aus dem
    Query-String und ist für Schlüssel Pflicht (sonst würden z. B. Listen über
    alle Orgs des Besitzers sichtbar). `org="none"`: kein Org-Bezug.
    """
    if scope is not None and scope not in SCOPE_PERMISSIONS:
        raise ValueError(f"Unbekannter Scope: {scope}")

    def mark(func: _F) -> _F:
        func.__api_key_rule__ = EndpointRule(scope=scope, org=org)  # type: ignore[attr-defined]
        return func

    return mark


def allowed_scope(endpoint: Callable | None) -> EndpointRule | None:
    """Regel eines Endpunkts oder None (= für Schlüssel gesperrt)."""
    return getattr(endpoint, "__api_key_rule__", None)


# ---------------------------------------------------------------------------
# Schlüssel erzeugen und prüfen
# ---------------------------------------------------------------------------


def generate_key() -> str:
    return KEY_PREFIX + "".join(secrets.choice(_ALPHABET) for _ in range(_SECRET_LENGTH))


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def looks_like_api_key(token: str | None) -> bool:
    return bool(token) and token.startswith(KEY_PREFIX)


def _as_aware(value: datetime | None) -> datetime | None:
    # SQLite liefert naive Zeitstempel zurück; MySQL je nach Treiber ebenfalls.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _request_org_id(request: Request, rule: EndpointRule) -> int | None:
    if rule.org == "none":
        return None
    raw = request.path_params.get("org_id") if rule.org == "path" else request.query_params.get("org_id")
    if raw is None:
        raise PermissionDeniedError("API-Schlüssel brauchen hier eine org_id")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise PermissionDeniedError("Ungültige org_id") from exc


async def authenticate_api_key(db: AsyncSession, raw: str, request: Request) -> User:
    """Prüft einen `nxp_…`-Schlüssel gegen DB, Endpunkt, Scope und Org-Bindung.

    401 bei unbekanntem/widerrufenem/abgelaufenem Schlüssel oder inaktivem
    Besitzer, 403 wenn Endpunkt, Scope oder Org nicht passen. Gibt den
    Besitzer zurück, mit `api_key_context` für `resolve_permissions`.
    """
    key = (
        await db.execute(select(ApiKey).where(ApiKey.prefix == raw[:VISIBLE_PREFIX_LENGTH]))
    ).scalar_one_or_none()
    # Vergleich auch ohne Treffer, damit die Laufzeit nicht verrät, ob ein
    # Präfix existiert.
    expected = key.key_hash if key is not None else hash_key("")
    if not hmac.compare_digest(hash_key(raw), expected) or key is None:
        raise UnauthorizedError("Ungültiger API-Schlüssel")

    now = datetime.now(timezone.utc)
    if key.revoked_at is not None:
        raise UnauthorizedError("API-Schlüssel wurde widerrufen")
    expires_at = _as_aware(key.expires_at)
    if expires_at is not None and expires_at <= now:
        raise UnauthorizedError("API-Schlüssel ist abgelaufen")

    user = await db.get(User, key.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")

    if request.method.upper() == "DELETE":
        raise PermissionDeniedError("Mit API-Schlüsseln wird nichts gelöscht")
    rule = allowed_scope(request.scope.get("endpoint"))
    if rule is None:
        raise PermissionDeniedError("Dieser Endpunkt ist für API-Schlüssel nicht freigegeben")
    scopes = frozenset(key.scopes or ())
    if rule.scope is not None and rule.scope not in scopes:
        raise PermissionDeniedError(f"API-Schlüssel ohne Scope '{rule.scope}'")
    org_ids = frozenset(key.org_ids)
    org_id = _request_org_id(request, rule)
    if org_id is not None and org_id not in org_ids:
        raise PermissionDeniedError("API-Schlüssel ist für diese Organisation nicht freigegeben")

    last_used = _as_aware(key.last_used_at)
    if last_used is None or now - last_used >= _LAST_USED_GRANULARITY:
        key.last_used_at = now

    user.api_key_context = ApiKeyContext(
        key_id=key.id, prefix=key.prefix, scopes=scopes, org_ids=org_ids
    )
    current_api_key_prefix.set(key.prefix)
    return user
