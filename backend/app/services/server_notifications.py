"""Benachrichtigungen zu Server-Ereignissen an das zuständige Publikum.

Drei Stellen melden dasselbe: der Docker-Event-Listener (Absturz), der
Aktions-Endpunkt (jemand drückt Start/Stopp/Neustart) und der Zeitplan-Läufer.
Ohne einen gemeinsamen Weg stünde die Empfängerermittlung dreimal im Code — und
spätestens beim ersten Rechte-Umbau driften die Kopien auseinander.

**Der Empfängerkreis ist nicht einfach „die Org".** Eine von einem Super-Admin
angelegte Org hat keine Owner-Zeile in `org_memberships` — der Betreiber ist
dort also kein Mitglied und bekäme über die Mitgliedschaft nie etwas mit,
obwohl ihm die Server gehören. Deshalb kommen Super-Admins hinzu, **sofern sie
Push gekoppelt haben**: das ist ihre ausdrückliche Willensbekundung, über den
Betrieb informiert zu werden, und es verschont die übrigen Super-Admin-Konten
(Dienstkonten wie `admin`) vor Meldungen zu jedem fremden Server.

Wie `create_notification` wird hier **nicht committet**: das Ereignis gehört zur
Transaktion des Aufrufers.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.user import User
from app.services.notifications import create_notification

logger = logging.getLogger(__name__)

# Rollenwert in `users.global_role` für den Betreiber.
_SUPER_ADMIN = "super_admin"


async def _recipients(
    db: AsyncSession, server: Server, actor_user_id: int | None
) -> list[int]:
    """Wer über dieses Server-Ereignis zu informieren ist.

    Mitglieder der Org **plus** Super-Admins mit gekoppeltem Push. Der Auslöser
    ist nur dabei, wenn er es im Profil ausdrücklich verlangt hat
    (`ntfy_own_actions`).
    """
    members = await db.execute(
        select(OrgMembership.user_id).where(OrgMembership.org_id == server.org_id)
    )
    ids = {row[0] for row in members.all()}

    operators = await db.execute(
        select(User.id).where(
            User.global_role == _SUPER_ADMIN,
            User.ntfy_enabled.is_(True),
        )
    )
    ids.update(row[0] for row in operators.all())

    if actor_user_id is not None and actor_user_id in ids:
        wants_own = await db.scalar(
            select(User.ntfy_own_actions).where(User.id == actor_user_id)
        )
        if not wants_own:
            ids.discard(actor_user_id)

    return sorted(ids)


async def notify_org_members(
    db: AsyncSession,
    server: Server,
    *,
    type: str,
    title: str,
    message: str,
    actor_user_id: int | None = None,
    extra_data: dict | None = None,
) -> int:
    """Über ein Server-Ereignis informieren.

    `actor_user_id` ist, wer die Aktion ausgelöst hat. Er bekommt die Meldung
    nur, wenn er im Profil „auch meine eigenen Aktionen" gesetzt hat — sonst
    meldet ihm das Panel, was er gerade selbst angestoßen hat.

    Gibt die Zahl der erzeugten Benachrichtigungen zurück — nützlich für Tests
    und um im Log zu sehen, ob überhaupt jemand erreicht wurde.
    """
    user_ids = await _recipients(db, server, actor_user_id)
    if not user_ids:
        return 0

    data = {"server_id": server.id, "org_id": server.org_id}
    if extra_data:
        data.update(extra_data)

    for user_id in user_ids:
        await create_notification(
            db,
            user_id=user_id,
            type=type,
            title=title,
            message=message,
            data=data,
        )
    return len(user_ids)
