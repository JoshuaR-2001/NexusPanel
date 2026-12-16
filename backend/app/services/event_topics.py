"""Topic-Namen für Live-Ereignisse und die Zugriffsprüfung dazu.

Jedes Präfix hat genau eine Prüffunktion in `_GUARDS`. Ein Topic ohne
registrierten Guard wird abgelehnt — ein neues Topic ist damit unbenutzbar,
solange niemand die Rechtefrage beantwortet hat, statt versehentlich offen
zu stehen.

**Super-Admins sind hier bewusst nicht ausgenommen.** Ein Super-Admin ohne
Mitgliedschaft kann `org:`- und `server:`-Topics nicht abonnieren und sieht
dort keine Live-Aktualisierung. Das ist die sichere Richtung; falls der
Betreiber-Bereich Live-Daten braucht, wird das eine eigene, bewusst
entschiedene Erweiterung.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import OrgMembership
from app.models.server import Server
from app.models.ticket import Ticket

logger = logging.getLogger(__name__)


def topic_user(user_id: int) -> str:
    return f"user:{user_id}"


def topic_org(org_id: int) -> str:
    return f"org:{org_id}"


def topic_server(server_id: int) -> str:
    return f"server:{server_id}"


def topic_ticket(ticket_id: int) -> str:
    return f"ticket:{ticket_id}"


def parse_topic(topic: str) -> tuple[str, int] | None:
    """`"server:42"` → `("server", 42)`. Bei Unfug `None`."""
    prefix, separator, raw_id = topic.partition(":")
    if not prefix or not separator or not raw_id:
        return None
    try:
        return prefix, int(raw_id)
    except ValueError:
        return None


async def _is_org_member(db: AsyncSession, user_id: int, org_id: int) -> bool:
    result = await db.execute(
        select(OrgMembership.id).where(
            OrgMembership.org_id == org_id,
            OrgMembership.user_id == user_id,
        )
    )
    return result.scalar_one_or_none() is not None


async def _guard_user(db: AsyncSession, user_id: int, target_id: int) -> bool:
    return user_id == target_id


async def _guard_org(db: AsyncSession, user_id: int, org_id: int) -> bool:
    return await _is_org_member(db, user_id, org_id)


async def _guard_server(db: AsyncSession, user_id: int, server_id: int) -> bool:
    server = await db.get(Server, server_id)
    if server is None:
        return False
    return await _is_org_member(db, user_id, server.org_id)


async def _guard_ticket(db: AsyncSession, user_id: int, ticket_id: int) -> bool:
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        return False
    if ticket.user_id == user_id:
        return True
    if ticket.org_id is None:
        # Ticket ohne Org geht direkt an den Betreiber — nur der Ersteller
        # bekommt hier Live-Ereignisse.
        return False
    # Dieselbe Regel wie beim Lesen per REST (api/tickets): fremde Tickets der
    # Org sieht nur, wer `ticket.view` hat — nicht jedes Mitglied.
    from app.core.permissions import resolve_permissions
    from app.models.user import User

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        return False
    return (await resolve_permissions(db, user, ticket.org_id)).has("ticket.view")


_GUARDS = {
    "user": _guard_user,
    "org": _guard_org,
    "server": _guard_server,
    "ticket": _guard_ticket,
}


async def _is_super_admin(db: AsyncSession, user_id: int) -> bool:
    from app.models.user import User

    row = (
        await db.execute(select(User.global_role, User.is_active).where(User.id == user_id))
    ).first()
    return bool(row and row[1] and row[0] == "super_admin")


async def may_subscribe(db: AsyncSession, user_id: int, topic: str) -> bool:
    """Darf `user_id` dieses Topic abonnieren? Unbekanntes Präfix → nein.

    Super-Admins haben bewusst KEINE Org-Mitgliedschaft (Zugriff läuft über
    die globale Rolle, siehe `get_org_membership`). Dieselbe Regel gilt hier —
    sonst bekäme ausgerechnet der Betreiber keine Live-Ereignisse und müsste
    jede Seite von Hand neu laden. `user:`-Topics bleiben strikt persönlich.
    """
    parsed = parse_topic(topic)
    if parsed is None:
        return False
    prefix, target_id = parsed
    guard = _GUARDS.get(prefix)
    if guard is None:
        logger.warning("Abo für unbekanntes Topic-Präfix abgelehnt: %s", topic)
        return False
    if await guard(db, user_id, target_id):
        return True
    if prefix != "user" and await _is_super_admin(db, user_id):
        if prefix == "server":
            return await db.get(Server, target_id) is not None
        return True
    return False


def publish_server_event(server, event_type: str, **extra) -> None:
    """Server-Ereignis an Server- und Org-Topic melden.

    `server.created` / `server.updated` / `server.deleted` — damit Listen und
    Detailseiten ohne Neuladen aktuell bleiben (z. B. neue Container-ID nach
    „Neu erstellen“, geänderte Limits, umbenannter Server).
    Erst nach dem Commit aufrufen — wer daraufhin per REST nachlädt, soll den
    neuen Stand lesen. `org_id=` in `extra` lenkt auf ein anderes Org-Topic (Übertragen).
    """
    from app.services import events

    payload = {
        "server_id": server.id,
        "org_id": server.org_id,
        "status": server.status,
        "container_id": server.container_id,
        **extra,
    }
    events.publish(topic_server(server.id), event_type, payload)
    events.publish(topic_org(payload["org_id"]), event_type, payload)


def publish_backup_event(server_id: int) -> None:
    """`backup.updated` an das Server-Topic: die Backup-Liste lädt per REST nach.

    Für angelegt, fertig/fehlgeschlagen (auch rotierte Backups) und gelöscht —
    auch bei geplanten Backups, die sonst erst nach Neuladen auftauchen.
    Erst nach dem Commit aufrufen.
    """
    from app.services import events

    events.publish(topic_server(server_id), "backup.updated", {"server_id": server_id})
