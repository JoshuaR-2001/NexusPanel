"""Eingeschränkte API-Schlüssel verwalten: anlegen, auflisten, widerrufen.

Verwaltet wird nur mit einer normalen Sitzung (Cookie/JWT) — ein Schlüssel
kann keine Schlüssel anlegen oder widerrufen (die Endpunkte tragen kein
`@api_key_access`). Jeder verwaltet seine eigenen Schlüssel; der Super-Admin
sieht und widerruft zusätzlich alle (`?all=true`). Anlegen nur für sich
selbst: ein Schlüssel im Namen eines anderen Kontos wäre eine Impersonation
ohne dessen Wissen.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.dependencies import get_current_user
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.api_key import ApiKey, ApiKeyOrg
from app.models.base import get_db
from app.models.organization import Organization, OrgMembership
from app.models.user import User
from app.schemas.api_key import (
    SCOPE_ORDER,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyCurrent,
    ApiKeyResponse,
)
from app.services.api_keys import (
    MAX_ACTIVE_KEYS_PER_USER,
    VISIBLE_PREFIX_LENGTH,
    api_key_access,
    generate_key,
    hash_key,
)

router = APIRouter(prefix="/api/api-keys", tags=["API-Schlüssel"])


def _is_super_admin(user: User) -> bool:
    return user.global_role == GlobalRole.SUPER_ADMIN.value


def _serialize(key: ApiKey, username: str | None = None) -> dict:
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "scopes": [s for s in SCOPE_ORDER if s in set(key.scopes or ())],
        "org_ids": key.org_ids,
        "user_id": key.user_id,
        "username": username,
        "created_at": key.created_at,
        "expires_at": key.expires_at,
        "last_used_at": key.last_used_at,
        "revoked_at": key.revoked_at,
    }


@router.get("", response_model=list[ApiKeyResponse])
async def list_api_keys(
    all_users: bool = Query(False, alias="all"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Eigene Schlüssel (ohne Klartext); Super-Admin mit `?all=true` alle."""
    if all_users and not _is_super_admin(user):
        raise PermissionDeniedError("Nur Super-Admins sehen alle API-Schlüssel")
    query = select(ApiKey).order_by(ApiKey.id)
    if not all_users:
        query = query.where(ApiKey.user_id == user.id)
    keys = list((await db.execute(query)).scalars().all())
    user_ids = {k.user_id for k in keys}
    names: dict[int, str] = {}
    if user_ids:
        rows = await db.execute(select(User.id, User.username).where(User.id.in_(user_ids)))
        names = {uid: name for uid, name in rows.all()}
    return [_serialize(k, names.get(k.user_id)) for k in keys]


@router.post("", response_model=ApiKeyCreated, status_code=201)
async def create_api_key(
    data: ApiKeyCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Neuen Schlüssel für das eigene Konto anlegen. Der Klartext steht nur in dieser Antwort."""
    orgs = list(
        (await db.execute(select(Organization).where(Organization.id.in_(data.org_ids)))).scalars().all()
    )
    if len(orgs) != len(data.org_ids):
        raise AppError("VALIDATION_ERROR", "Unbekannte Organisation in org_ids", 400)
    if not _is_super_admin(user):
        member_of = set(
            (
                await db.execute(
                    select(OrgMembership.org_id).where(
                        OrgMembership.user_id == user.id,
                        OrgMembership.org_id.in_(data.org_ids),
                    )
                )
            ).scalars().all()
        )
        if member_of != set(data.org_ids):
            raise PermissionDeniedError("Schlüssel nur für Organisationen, in denen du Mitglied bist")

    active = await db.scalar(
        select(func.count(ApiKey.id)).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))
    )
    if (active or 0) >= MAX_ACTIVE_KEYS_PER_USER:
        raise AppError(
            "API_KEY_LIMIT",
            f"Höchstens {MAX_ACTIVE_KEYS_PER_USER} aktive API-Schlüssel je Konto — bitte alte widerrufen",
            400,
        )

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=data.expires_in_days) if data.expires_in_days else None
    # Präfix-Kollision (48 Bit) ist praktisch ausgeschlossen; trotzdem prüfen,
    # der Unique-Index fängt den Rest.
    for _ in range(5):
        raw = generate_key()
        taken = await db.scalar(select(ApiKey.id).where(ApiKey.prefix == raw[:VISIBLE_PREFIX_LENGTH]))
        if taken is None:
            break
    else:  # pragma: no cover
        raise AppError("API_KEY_ERROR", "Konnte keinen eindeutigen Schlüssel erzeugen", 500)
    key = ApiKey(
        user_id=user.id,
        name=data.name,
        prefix=raw[:VISIBLE_PREFIX_LENGTH],
        key_hash=hash_key(raw),
        scopes=list(data.scopes),
        created_at=now,
        expires_at=expires_at,
        orgs=[ApiKeyOrg(org_id=org_id) for org_id in data.org_ids],
    )
    db.add(key)
    await db.flush()

    await log_activity(
        db=db,
        user_id=user.id,
        action="api_key.create",
        target_type="api_key",
        target_id=key.id,
        target_name=key.name,
        details={"prefix": key.prefix, "scopes": list(data.scopes), "org_ids": list(data.org_ids)},
    )
    await db.flush()
    return {**_serialize(key, user.username), "key": raw}


@router.get("/current", response_model=ApiKeyCurrent)
@api_key_access(None, org="none")
async def current_api_key(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Beschreibt den Schlüssel, mit dem dieser Request kam (Scopes, Orgs, Besitzer)."""
    context = user.api_key_context
    if context is None:
        raise AppError("NO_API_KEY", "Nur mit einem API-Schlüssel abrufbar", 400)
    key = await db.get(ApiKey, context.key_id)
    orgs = (
        await db.execute(
            select(Organization).where(Organization.id.in_(context.org_ids)).order_by(Organization.id)
        )
    ).scalars().all()
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "scopes": [s for s in SCOPE_ORDER if s in context.scopes],
        "orgs": [{"id": o.id, "name": o.name} for o in orgs],
        "user": {"id": user.id, "username": user.username},
        "expires_at": key.expires_at,
    }


@router.delete("/{key_id}", status_code=204)
async def revoke_api_key(
    key_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Schlüssel widerrufen (sofort wirksam). Eigene Schlüssel; Super-Admin alle."""
    key = await db.get(ApiKey, key_id)
    if key is None or (key.user_id != user.id and not _is_super_admin(user)):
        raise NotFoundError("API-Schlüssel", key_id)
    if key.revoked_at is None:
        key.revoked_at = datetime.now(timezone.utc)
        await log_activity(
            db=db,
            user_id=user.id,
            action="api_key.revoke",
            target_type="api_key",
            target_id=key.id,
            target_name=key.name,
            details={"prefix": key.prefix, "owner_user_id": key.user_id},
        )
    await db.flush()
