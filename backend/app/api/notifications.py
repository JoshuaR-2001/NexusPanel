"""Notifications-Endpoints für Profil-Nachrichten."""

import json
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.core.errors import AppError
from app.models.base import get_db
from app.models.notification import Notification
from app.models.user import User
from app.services import events
from app.services.event_topics import topic_user

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


class NotificationResponse(BaseModel):
    """Response-Schema für eine Benachrichtigung.

    Nach außen heißt das Feld **`data`**, gelesen wird die Spalte `data_json`
    (Text) — dafür der Alias. Unlesbares JSON wird zu `None` statt zu einem
    Fehler: eine kaputte Zeile darf die ganze Liste nicht unbrauchbar machen.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    type: str
    title: str
    message: str
    is_read: bool
    data: dict | None = Field(default=None, validation_alias="data_json")
    created_at: datetime

    @field_validator("data", mode="before")
    @classmethod
    def _parse_data(cls, value: object) -> dict | None:
        if isinstance(value, dict):
            return value
        if value is None:
            return None
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None


@router.get("", response_model=list[NotificationResponse])
async def list_notifications(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Notification]:
    """Alle ungelesenen und neuesten Benachrichtigungen abrufen."""
    result = await db.execute(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
        .limit(50)
    )
    return list(result.scalars().all())


@router.post("/{notification_id}/read")
async def mark_as_read(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Benachrichtigung als gelesen markieren."""
    notification = await db.get(Notification, notification_id)
    if notification is None:
        raise AppError("NOT_FOUND", "Benachrichtigung nicht gefunden", 404)
    if notification.user_id != user.id:
        raise AppError("FORBIDDEN", "Keine Berechtigung", 403)
    notification.is_read = True
    await db.commit()

    # Hält mehrere offene Tabs desselben Nutzers gleich — sonst zeigt der eine
    # weiterhin einen Zähler für etwas, das im anderen längst gelesen wurde.
    events.publish(
        topic_user(user.id), "notification.read", {"id": notification_id}
    )
    return {"success": True, "notification_id": notification_id}


@router.post("/unread/count")
async def get_unread_count(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Anzahl der ungelesenen Benachrichtigungen abrufen."""
    result = await db.execute(
        select(func.count(Notification.id))
        .where(Notification.user_id == user.id, Notification.is_read == False)  # noqa: E712
    )
    count = result.scalar()
    return {"unread_count": count}
