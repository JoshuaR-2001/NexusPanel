"""FastAPI-Dependencies für Auth und Org-Kontext."""

import hashlib
import hmac

from fastapi import Cookie, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import decode_access_token
from app.core.errors import AppError, NotFoundError, UnauthorizedError
from app.core.permissions import GlobalRole, load_membership
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.user import User
from app.services.api_keys import (
    authenticate_api_key,
    current_api_key_prefix,
    looks_like_api_key,
)


async def get_current_user(
    request: Request,
    authorization: str | None = Header(None),
    nx_access: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Aktuellen Benutzer aus JWT-Token oder API-Schlüssel ermitteln.

    Rangfolge:
      0. `Authorization: Bearer nxp_…` — eingeschränkter API-Schlüssel
         (services/api_keys.py). Hat Vorrang vor dem Cookie: wer einen
         Schlüssel schickt, will ausdrücklich dessen engere Rechte.
      1. HttpOnly-Cookie `nx_access` — Standard seit K7.
      2. `Authorization: Bearer …` — Legacy, weiterhin akzeptiert. Ermöglicht
         Non-Browser-Clients (CLI, curl) und den Übergang während der Migration.
    """
    current_api_key_prefix.set(None)
    if authorization and authorization.startswith("Bearer "):
        bearer_token = authorization[7:]
        if looks_like_api_key(bearer_token):
            return await authenticate_api_key(db, bearer_token, request)

    token: str | None = None
    if nx_access:
        token = nx_access
    elif authorization:
        if not authorization.startswith("Bearer "):
            raise UnauthorizedError("Ungültiges Authorization-Format")
        token = authorization[7:]

    if not token:
        raise UnauthorizedError("Kein Auth-Token (weder Cookie noch Header)")

    payload = decode_access_token(token)

    if payload.get("type") == "refresh":
        raise UnauthorizedError("Refresh-Token nicht für reguläre Requests erlaubt")

    user_id = int(payload["sub"])
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        raise UnauthorizedError("Benutzer nicht gefunden oder deaktiviert")

    if user.current_token_hash:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        # Konstant-zeit-Vergleich verhindert Timing-Leaks beim Hash-Match.
        if not hmac.compare_digest(token_hash, user.current_token_hash):
            raise UnauthorizedError("Token wurde widerrufen")

    return user


async def get_org_membership(
    org_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrgMembership | None:
    """Org-Mitgliedschaft des aktuellen Benutzers laden.

    Super-Admins ohne echte Membership bekommen None zurück (statt einer
    virtuellen Membership). Für Permission-Checks bitte `resolve_permissions`
    bzw. die `require()`-Dependency aus `app.core.permissions` verwenden.
    """
    membership = await load_membership(db, user.id, org_id)

    if membership is None and user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise NotFoundError("Organisation", org_id)

    return membership


async def require_billing_enabled(
    org_id: int,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Sperrt alle Billing-Endpunkte einer Org, wenn `billing_enabled` aus ist.

    Als **Router**-Dependency eingehängt (`api/billing.py` und die
    org-bezogenen Router in `api/admin/billing.py`), damit kein neuer Endpunkt
    die Prüfung versehentlich vergisst.

    Bewusst **ohne** Auth-Abhängigkeit: die Endpunkte prüfen Berechtigungen
    selbst, und diese Dependency soll nur die Frage „ist Billing für diese Org
    überhaupt eingeschaltet" beantworten. Der Schalter gilt auch für
    Super-Admins — das ist die Konsequenz der Entscheidung „beides gekoppelt"
    (Org-Sicht und Admin-Tab zusammen). Der Schalter selbst liegt außerhalb des
    Billing-Bereichs (Org-Modal unter Super-Admin -> Organisationen), es kann
    sich also niemand dauerhaft aussperren.

    403 statt 404: eine generische „nicht gefunden"-Meldung würde im Frontend
    als Fehler erscheinen, obwohl es ein gewollter Zustand ist. Der eigene Code
    `BILLING_DISABLED` lässt sich im Frontend unterscheiden.
    """
    from app.models.organization import Organization

    org = await db.get(Organization, org_id)
    if org is None:
        raise NotFoundError("Organisation", org_id)
    if not org.billing_enabled:
        raise AppError(
            "BILLING_DISABLED",
            "Für diese Organisation ist die Abrechnung deaktiviert",
            403,
        )
