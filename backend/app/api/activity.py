"""Activity-Log-Endpoints und Hilfsfunktionen."""

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.activity_log import ActivityLog
from app.models.base import get_db
from app.models.organization import OrgMembership
from app.models.user import User
from app.services.api_keys import api_key_access, current_api_key_prefix

router = APIRouter(prefix="/api/activity", tags=["Activity"])


async def log_activity(
    db: AsyncSession,
    user_id: int,
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    target_name: str | None = None,
    org_id: int | None = None,
    details: dict | None = None,
    ip_address: str | None = None,
) -> None:
    """Aktivität in die Datenbank loggen.

    Kam der Request mit einem API-Schlüssel, steht dessen Präfix unter
    `details.api_key` — so ist im Log sichtbar, dass ein Skript/Agent und nicht
    die Person selbst gehandelt hat.
    """
    api_key_prefix = current_api_key_prefix.get()
    if api_key_prefix:
        details = {**(details or {}), "api_key": api_key_prefix}
    entry = ActivityLog(
        user_id=user_id,
        org_id=org_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        details=json.dumps(details) if details else None,
        ip_address=ip_address,
    )
    db.add(entry)


@router.get("")
@api_key_access("lesen", org="query")
async def list_activity(
    org_id: int | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    # Support für alte 'limit' Parameter
    limit: int | None = Query(None, deprecated=True),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Aktivitäts-Log abrufen."""
    offset = (page - 1) * page_size

    # Support für alte 'limit' Parameter (deprecated)
    if limit is not None:
        page_size = min(limit, 200)

    conditions = []

    if org_id is not None:
        # Das Protokoll einer Org enthält IP-Adressen und Aktionen aller
        # Mitglieder — Mitgliedschaft allein reicht nicht, es braucht
        # `org.settings.view` (Owner/Admin/Billing; Super-Admin per Bypass).
        from app.core.permissions import check_permission_async

        await check_permission_async(db, user, org_id, "org.settings.view")
        conditions.append(ActivityLog.org_id == org_id)
    elif user.global_role != GlobalRole.SUPER_ADMIN:
        # Nicht-Admins sehen nur eigene Aktivitäten
        conditions.append(ActivityLog.user_id == user.id)

    # Paginierte Abfrage
    query_paged = (
        select(ActivityLog)
        .where(*conditions)
        .order_by(ActivityLog.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    result = await db.execute(query_paged)
    logs = result.scalars().all()

    # User-Namen laden
    user_ids = {log.user_id for log in logs}
    users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
    user_map = {u.id: u.username for u in users_result.scalars().all()}

    # Gesamtanzahl für Pagination — dieselben Bedingungen wie die Liste
    total_result = await db.execute(select(func.count(ActivityLog.id)).where(*conditions))
    total = total_result.scalar_one()

    return {
        "items": [
            {
                "id": log.id,
                "user_id": log.user_id,
                "username": user_map.get(log.user_id, "Unbekannt"),
                "org_id": log.org_id,
                "action": log.action,
                "target_type": log.target_type,
                "target_id": log.target_id,
                "target_name": log.target_name,
                "details": json.loads(log.details) if log.details else None,
                "ip_address": log.ip_address,
                "created_at": log.created_at.isoformat(),
            }
            for log in logs
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }
