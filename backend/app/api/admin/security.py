"""Login-Sicherheit im Super-Admin-Panel: Fehlversuche, Sperren, Kennzahlen.

Bewusst getrennt vom allgemeinen Aktivitäts-Log (`api/activity.py`): dort geht
es um Aktionen angemeldeter Nutzer, hier um Versuche, überhaupt erst
hineinzukommen — inklusive Benutzernamen, die es gar nicht gibt. Die Daten sind
ausschließlich für Super-Admins sichtbar; sie enthalten IP-Adressen und
User-Agents fremder Personen.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.activity import log_activity
from app.core.dependencies import get_current_user
from app.core.errors import AppError, PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.base import get_db
from app.models.login_security import LoginAttempt, LoginLockout
from app.models.user import User
from app.services import login_guard
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/admin/security", tags=["Admin Security"])


def _require_super_admin(user: User) -> None:
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super-Admins haben Zugriff auf die Login-Sicherheit")


def _iso(value: datetime | None) -> str | None:
    """Zeitstempel als ISO-8601 mit Zeitzone.

    MySQL gibt `DATETIME` ohne `tzinfo` zurück; geschrieben wurde immer UTC.
    Ohne das explizite Anheften interpretiert der Browser die Zeit als lokal
    und zeigt sie um den UTC-Offset verschoben an.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


@router.get("/attempts")
async def list_login_attempts(
    username: str | None = Query(None, description="Teilstring des Benutzernamens"),
    ip_address: str | None = Query(None, description="Teilstring der IP-Adresse"),
    reason: str | None = Query(None, description="Filter auf einen Grund"),
    only_failures: bool = Query(True, description="Erfolgreiche Anmeldungen ausblenden"),
    hours: int = Query(168, ge=1, le=24 * 90, description="Zeitfenster in Stunden"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Chronologische Liste der Anmeldeversuche mit Filtern."""
    _require_super_admin(user)

    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    conditions = [LoginAttempt.created_at >= since]

    if only_failures:
        conditions.append(LoginAttempt.reason != login_guard.REASON_SUCCESS)
    if username:
        conditions.append(LoginAttempt.username_key.like(f"%{username.strip().lower()}%"))
    if ip_address:
        conditions.append(LoginAttempt.ip_address.like(f"%{ip_address.strip()}%"))
    if reason:
        conditions.append(LoginAttempt.reason == reason)

    total = int(
        (
            await db.execute(
                select(func.count()).select_from(LoginAttempt).where(*conditions)
            )
        ).scalar()
        or 0
    )

    rows = (
        await db.execute(
            select(LoginAttempt)
            .where(*conditions)
            .order_by(LoginAttempt.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": row.id,
                "username": row.username_raw,
                "username_key": row.username_key,
                "user_id": row.user_id,
                "ip_address": row.ip_address,
                "user_agent": row.user_agent,
                "reason": row.reason,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ],
    }


@router.get("/lockouts")
async def list_lockouts(
    active_only: bool = Query(True),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Sperren auflisten.

    `active_only=false` zeigt auch abgelaufene Zeilen — deren `level` bestimmt,
    wie lange die nächste Sperre desselben Schlüssels dauert.
    """
    _require_super_admin(user)

    now = datetime.now(timezone.utc)
    query = select(LoginLockout).order_by(LoginLockout.updated_at.desc())
    if active_only:
        query = query.where(LoginLockout.locked_until > now)

    rows = (await db.execute(query)).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "scope": row.scope,
                "key": row.lock_key,
                "level": row.level,
                "failed_count": row.failed_count,
                "locked_until": _iso(row.locked_until),
                "is_active": bool(
                    row.locked_until
                    and (
                        row.locked_until.replace(tzinfo=timezone.utc)
                        if row.locked_until.tzinfo is None
                        else row.locked_until
                    )
                    > now
                ),
                "last_ip": row.last_ip,
                "last_username": row.last_username,
                "updated_at": _iso(row.updated_at),
            }
            for row in rows
        ]
    }


class UnlockRequest(BaseModel):
    scope: str
    key: str


@router.post("/unlock")
async def unlock_login(
    data: UnlockRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Sperre aufheben und Eskalationsstufe zurücksetzen."""
    _require_super_admin(user)

    if data.scope not in (
        login_guard.SCOPE_ACCOUNT,
        login_guard.SCOPE_ACCOUNT_IP,
        login_guard.SCOPE_IP,
    ):
        raise AppError("INVALID_SCOPE", "Unbekannter Sperr-Bereich", 400)

    removed = await login_guard.unlock(data.scope, data.key)
    if not removed:
        raise AppError("LOCKOUT_NOT_FOUND", "Keine Sperre für diesen Schlüssel", 404)

    # Das Entsperren ist eine Admin-Handlung und gehört in die Audit-Spur.
    await log_activity(
        db=db,
        user_id=user.id,
        action="security.unlock",
        target_type="login_lockout",
        target_name=f"{data.scope}:{data.key}",
        details={"scope": data.scope, "key": data.key},
    )
    return {"unlocked": True, "scope": data.scope, "key": data.key}


@router.get("/stats")
async def security_stats(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Kennzahlen für die Kopfzeile des Sicherheitsbereichs."""
    _require_super_admin(user)

    now = datetime.now(timezone.utc)
    day_ago = now - timedelta(hours=24)
    week_ago = now - timedelta(days=7)

    async def _count(*conditions) -> int:
        result = await db.execute(
            select(func.count()).select_from(LoginAttempt).where(*conditions)
        )
        return int(result.scalar() or 0)

    failures_24h = await _count(
        LoginAttempt.created_at >= day_ago,
        LoginAttempt.reason != login_guard.REASON_SUCCESS,
    )
    failures_7d = await _count(
        LoginAttempt.created_at >= week_ago,
        LoginAttempt.reason != login_guard.REASON_SUCCESS,
    )
    successes_24h = await _count(
        LoginAttempt.created_at >= day_ago,
        LoginAttempt.reason == login_guard.REASON_SUCCESS,
    )

    active_lockouts = int(
        (
            await db.execute(
                select(func.count())
                .select_from(LoginLockout)
                .where(LoginLockout.locked_until > now)
            )
        ).scalar()
        or 0
    )

    # Auffälligste Quellen der letzten 24 Stunden.
    top_ips = (
        await db.execute(
            select(LoginAttempt.ip_address, func.count().label("cnt"))
            .where(
                LoginAttempt.created_at >= day_ago,
                LoginAttempt.reason != login_guard.REASON_SUCCESS,
            )
            .group_by(LoginAttempt.ip_address)
            .order_by(func.count().desc())
            .limit(5)
        )
    ).all()

    top_usernames = (
        await db.execute(
            select(LoginAttempt.username_key, func.count().label("cnt"))
            .where(
                LoginAttempt.created_at >= day_ago,
                LoginAttempt.reason != login_guard.REASON_SUCCESS,
            )
            .group_by(LoginAttempt.username_key)
            .order_by(func.count().desc())
            .limit(5)
        )
    ).all()

    return {
        "failures_24h": failures_24h,
        "failures_7d": failures_7d,
        "successes_24h": successes_24h,
        "active_lockouts": active_lockouts,
        "top_ips": [{"ip_address": ip, "count": cnt} for ip, cnt in top_ips],
        "top_usernames": [{"username": name, "count": cnt} for name, cnt in top_usernames],
        "config": {
            "max_failures": login_guard.settings.login_max_failures,
            "ip_max_failures": login_guard.settings.login_ip_max_failures,
            "window_minutes": login_guard.settings.login_failure_window_minutes,
            "lock_durations_minutes": login_guard._lock_durations(),
        },
    }
