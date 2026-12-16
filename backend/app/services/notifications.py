"""Benachrichtigungen anlegen — der einzige Weg, der auch live zustellt.

Wer `Notification(...)` von Hand baut, erzeugt eine Zeile, die im Panel erst
nach einem Neuladen sichtbar wird — und keinen Push. Deshalb geht alles über
diese Funktion.
"""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification
from app.services import events, ntfy
from app.services.event_topics import topic_user


async def create_notification(
    db: AsyncSession,
    user_id: int,
    type: str,
    title: str,
    message: str,
    data: dict | None = None,
) -> Notification:
    """Benachrichtigung anlegen, flushen, live publizieren und pushen.

    Der Commit bleibt beim Aufrufer — die Benachrichtigung gehört meist zur
    selben Transaktion wie der auslösende Vorgang. Das Ereignis geht dennoch
    sofort raus: eine zurückgerollte Transaktion erzeugte also eine Meldung,
    die nicht in der Liste steht. Bewusst in Kauf genommen, weil die Alternative
    (Publish nach Commit) einen Commit-Hook je Aufrufer bräuchte und ein
    Rollback an diesen Stellen den Vorgang ohnehin abbricht. Für den ntfy-Push
    gilt dasselbe — mit dem Unterschied, dass er sich nicht zurücknehmen lässt.
    """
    notification = Notification(
        user_id=user_id,
        type=type,
        title=title,
        message=message,
        data_json=json.dumps(data) if data is not None else None,
        is_read=False,
    )
    db.add(notification)
    await db.flush()

    events.publish(
        topic_user(user_id),
        "notification.created",
        {
            "id": notification.id,
            "type": type,
            "title": title,
            "message": message,
            "data": data,
            "created_at": (
                notification.created_at.isoformat() if notification.created_at else None
            ),
        },
    )

    # Push ans Handy. Liest die Einstellungen des Nutzers und stößt den Versand
    # als Hintergrund-Task an — ein langsamer oder toter ntfy-Server hält den
    # laufenden Request nicht auf.
    await ntfy.push_for_user(db, user_id, type, title, message, data)

    return notification
