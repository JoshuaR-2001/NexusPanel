"""Ticket-API für Fehlerberichte und Support-Anfragen."""

import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select, update, delete as sql_delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api.activity import log_activity
from app.core.dependencies import get_current_user, get_db
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole, resolve_permissions
from app.models.base import get_db as get_db_session
from app.models.org_role import OrgRole, OrgRolePermission
from app.models.organization import OrgMembership
from app.models.ticket import Ticket, TicketKind, TicketLevel, TicketStatus, TicketPriority
from app.models.ticket_comment import TicketComment
from app.models.user import User
from app.schemas.ticket import (
    TicketCreate,
    TicketResponse,
    TicketUpdate,
    TicketStatusUpdate,
    TicketLevelUpdate,
    TicketsListResponse,
)
from app.schemas.ticket_comment import TicketCommentCreate, TicketCommentResponse
from app.services import events
from app.services.event_topics import topic_ticket
from app.services.notifications import create_notification

router = APIRouter(prefix="/api/tickets", tags=["Tickets"])


async def _require_org_membership(db: AsyncSession, user: User, org_id: int) -> None:
    """A3: Sicherstellt, dass der User Mitglied der Org ist (oder Super-Admin).

    Wird bei allen Ticket-Endpoints benutzt, die eine `org_id`-Referenz
    verwenden, um IDOR über gefälschte org_id-Werte zu verhindern.
    """
    if user.global_role == GlobalRole.SUPER_ADMIN:
        return
    result = await db.execute(
        select(OrgMembership).where(
            OrgMembership.user_id == user.id,
            OrgMembership.org_id == org_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise PermissionDeniedError("Kein Zugriff auf diese Organisation")


async def _has_org_ticket_perm(
    db: AsyncSession, user: User, org_id: int | None, perm: str
) -> bool:
    """Prüft nicht-werfend, ob der User die Ticket-Permission in der Org hat.

    Tickets ohne Org (Betreiber-Tickets von Usern ohne Organisation) haben
    keine Org-Rollen — dort greifen nur Ersteller- und Super-Admin-Rechte.
    """
    if org_id is None:
        return False
    perms = await resolve_permissions(db, user, org_id)
    return perms.has(perm)


async def _ticket_view_org_ids(db: AsyncSession, user: User) -> list[int]:
    """Alle Org-IDs, in denen der User `ticket.view` hat.

    Grundlage der Org-Sichtbarkeit: Owner/Admins (und Rollen mit ticket.view)
    sehen alle Tickets ihrer Organisation, nicht nur die eigenen.

    Eine Abfrage statt `resolve_permissions` je Mitgliedschaft; gleiche Regel
    wie dort für Nicht-Super-Admins: Rolle der Mitgliedschaft (aus derselben
    Org) trägt `ticket.view` oder `*`.
    """
    context = getattr(user, "api_key_context", None)
    if context is not None and "ticket.view" not in context.allowed_permissions():
        return []
    result = await db.execute(
        select(OrgMembership.org_id)
        .join(
            OrgRole,
            (OrgRole.id == OrgMembership.role_id)
            & (OrgRole.org_id == OrgMembership.org_id),
        )
        .join(OrgRolePermission, OrgRolePermission.role_id == OrgRole.id)
        .where(
            OrgMembership.user_id == user.id,
            OrgRolePermission.permission.in_(("ticket.view", "*")),
        )
        .distinct()
    )
    return [row[0] for row in result.all()]


@router.post("", response_model=TicketResponse)
async def create_ticket(
    data: TicketCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Ticket:
    """Neues Ticket erstellen (Fehlerbericht oder Support-Anfrage)."""
    # A3: Wenn org_id gesetzt ist, Membership prüfen — verhindert IDOR
    # (Anlegen von Tickets in fremden Organisationen).
    if data.org_id is not None:
        await _require_org_membership(db, user, data.org_id)

    # Correlation ID validieren (max 500 Zeichen) und Logs erkennen/entfernen
    correlation_id = data.correlation_id
    if correlation_id and len(correlation_id) > 500:
        # Wenn Logs erkannt werden (enthalt "[DEBUG]" oder "[ERROR]"), komplett verwerfen
        if "[DEBUG]" in correlation_id or "[ERROR]" in correlation_id:
            correlation_id = None
        else:
            # Abschneiden auf 500 Zeichen
            correlation_id = correlation_id[:500]

    ticket = Ticket(
        user_id=user.id,
        org_id=data.org_id,
        title=data.title,
        description=data.description,
        correlation_id=correlation_id,
        page_url=data.page_url,
        browser_info=data.browser_info,
        logs_json=json.dumps(data.logs) if data.logs else None,
        priority=data.priority or TicketPriority.MEDIUM,
        kind=data.kind or TicketKind.BUG,
        # Tickets pro Org: mit Org startet ein Ticket org-intern und kann
        # von Owner/Admins eskaliert werden. Ohne Org geht es direkt an
        # den Betreiber (es gibt keine Org-Ebene, die es bearbeiten könnte).
        level=TicketLevel.ORG if data.org_id is not None else TicketLevel.SUPER_ADMIN,
    )
    db.add(ticket)
    await db.flush()
    await db.refresh(ticket)

    # Activity Log
    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.create",
        target_type="ticket",
        target_id=ticket.id,
        target_name=ticket.title,
        details={"status": ticket.status, "priority": ticket.priority},
    )

    return ticket


@router.get("", response_model=TicketsListResponse)
async def list_tickets(
    status: TicketStatus | None = None,
    priority: TicketPriority | None = None,
    kind: TicketKind | None = None,
    level: TicketLevel | None = None,
    user_id: int | None = None,
    org_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Tickets auflisten (gefiltert nach Rolle).

    - Super Admin: Alle Tickets
    - User mit `ticket.view` in einer Org: eigene Tickets + alle Tickets
      dieser Org (Tickets sind org-gebunden)
    - Sonst: nur eigene Tickets
    """
    # WHERE-Bedingungen einmal aufbauen, für Liste UND Count verwenden
    conditions = []

    # Sichtbarkeit nach Rolle
    if user.global_role != GlobalRole.SUPER_ADMIN:
        viewable_orgs = await _ticket_view_org_ids(db, user)
        if viewable_orgs:
            conditions.append(
                or_(Ticket.user_id == user.id, Ticket.org_id.in_(viewable_orgs))
            )
        else:
            conditions.append(Ticket.user_id == user.id)

    # Optionale Filter
    if status:
        conditions.append(Ticket.status == status)
    if priority:
        conditions.append(Ticket.priority == priority)
    if kind:
        conditions.append(Ticket.kind == kind)
    if level:
        conditions.append(Ticket.level == level)
    if user_id is not None:
        # Nur für Super Admin
        if user.global_role == GlobalRole.SUPER_ADMIN:
            conditions.append(Ticket.user_id == user_id)
    if org_id is not None:
        # A3: Nicht-Admins dürfen nur nach org_id filtern, wenn sie Mitglied
        # sind. Verhindert Fingerprinting fremder Orgs über die Ergebnismenge.
        await _require_org_membership(db, user, org_id)
        conditions.append(Ticket.org_id == org_id)

    query = (
        select(Ticket)
        .options(defer(Ticket.logs_json))  # Log-Anhang nur in der Einzelansicht
        .where(*conditions)
        .order_by(Ticket.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(query)
    tickets = list(result.scalars().all())

    # Gesamtzahl für Pagination — identische Bedingungen wie die Liste
    total = (
        await db.execute(select(func.count()).select_from(Ticket).where(*conditions))
    ).scalar_one()

    return {
        "tickets": tickets,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{ticket_id}", response_model=TicketResponse)
async def get_ticket(
    ticket_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    """Einzelnes Ticket abrufen."""
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    # Berechtigung: Super-Admin, Ersteller oder ticket.view in der Ticket-Org
    if (
        user.global_role != GlobalRole.SUPER_ADMIN
        and ticket.user_id != user.id
        and not await _has_org_ticket_perm(db, user, ticket.org_id, "ticket.view")
    ):
        raise PermissionDeniedError("Kein Zugriff auf dieses Ticket")

    return TicketResponse.model_validate(ticket)


@router.patch("/{ticket_id}/status", response_model=TicketResponse)
async def update_ticket_status(
    ticket_id: int,
    data: TicketStatusUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Ticket:
    """Ticket-Status aktualisieren.

    Super Admin: darf alles (jeden Status, Priorität, Admin-Kommentar).
    Org-Ticket-Manager (`ticket.manage` in der Ticket-Org): jeden Status
    und Priorität — Admin-Kommentar bleibt dem Betreiber vorbehalten.
    Ticket-Ersteller: darf eigenes Ticket auf 'open', 'resolved' oder 'closed'
    setzen. 'in_progress', Priorität und Admin-Kommentar bleiben gesperrt.
    """
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    is_admin = user.global_role == GlobalRole.SUPER_ADMIN
    is_owner = ticket.user_id is not None and ticket.user_id == user.id
    is_org_manager = not is_admin and await _has_org_ticket_perm(
        db, user, ticket.org_id, "ticket.manage"
    )

    if not is_admin and not is_owner and not is_org_manager:
        raise PermissionDeniedError("Keine Berechtigung für dieses Ticket")

    if not is_admin:
        if not is_org_manager:
            if data.status not in (TicketStatus.OPEN, TicketStatus.RESOLVED, TicketStatus.CLOSED):
                raise PermissionDeniedError(
                    "Du kannst dein Ticket nur als gelöst markieren, schließen oder wieder öffnen"
                )
            if data.priority is not None:
                raise PermissionDeniedError("Priorität kann nur von Admin geändert werden")
        if data.admin_comment is not None:
            raise PermissionDeniedError("Admin-Kommentar kann nur vom Betreiber gesetzt werden")

    # Status aktualisieren
    ticket.status = data.status

    # Wenn resolved, auch resolved_at und resolved_by setzen
    if data.status == TicketStatus.RESOLVED:
        ticket.resolved_at = datetime.now(timezone.utc)
        ticket.resolved_by = user.id

    # Admin-Kommentar optional setzen
    if data.admin_comment:
        ticket.admin_comment = data.admin_comment

    # Priority optional aktualisieren
    if data.priority:
        ticket.priority = data.priority

    await db.flush()
    await db.refresh(ticket)

    events.publish(
        topic_ticket(ticket.id),
        "ticket.status",
        {
            "ticket_id": ticket.id,
            "status": str(ticket.status),
            "priority": str(ticket.priority),
        },
    )

    # Activity Log
    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.status.update",
        target_type="ticket",
        target_id=ticket.id,
        target_name=ticket.title,
        details={"new_status": data.status, "admin_comment": data.admin_comment},
    )

    return ticket


@router.delete("/{ticket_id}", status_code=204)
async def delete_ticket(
    ticket_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Ticket löschen (nur Super Admin)."""
    if user.global_role != GlobalRole.SUPER_ADMIN:
        raise PermissionDeniedError("Nur Super Admin kann Tickets löschen")

    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    await db.delete(ticket)
    await db.flush()

    # Activity Log
    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.delete",
        target_type="ticket",
        target_id=ticket_id,
        target_name=ticket.title,
        details={"deleted_by": user.username},
    )


@router.patch("/{ticket_id}/level", response_model=TicketResponse)
async def update_ticket_level(
    ticket_id: int,
    data: TicketLevelUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Ticket:
    """Zuständigkeits-Ebene ändern (Eskalation).

    - Org-Owner/Admin (`ticket.manage` in der Ticket-Org): darf ein Org-Ticket
      an den Betreiber eskalieren (org → super_admin). Zurückstufen nicht.
    - Super Admin: darf beide Richtungen (z. B. fälschlich eskalierte Tickets
      zurück an die Org geben).
    """
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    is_admin = user.global_role == GlobalRole.SUPER_ADMIN

    if not is_admin:
        if ticket.org_id is None:
            raise PermissionDeniedError("Ticket ist keiner Organisation zugeordnet")
        if not await _has_org_ticket_perm(db, user, ticket.org_id, "ticket.manage"):
            raise PermissionDeniedError(
                "Nur Org-Owner/Admins können Tickets an den Betreiber eskalieren"
            )
        if data.level != TicketLevel.SUPER_ADMIN:
            raise PermissionDeniedError(
                "Zurückstufen an die Org kann nur der Betreiber"
            )
    elif data.level == TicketLevel.ORG and ticket.org_id is None:
        # Ohne Org gibt es keine Org-Ebene, die das Ticket sehen würde
        raise HTTPException(
            status_code=422,
            detail="Ticket ohne Organisation kann nicht auf Org-Ebene gestuft werden",
        )

    old_level = ticket.level
    ticket.level = data.level
    await db.flush()
    await db.refresh(ticket)

    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.escalate" if data.level == TicketLevel.SUPER_ADMIN else "ticket.deescalate",
        target_type="ticket",
        target_id=ticket.id,
        target_name=ticket.title,
        details={"old_level": old_level, "new_level": data.level},
    )

    events.publish(
        topic_ticket(ticket.id),
        "ticket.level",
        {"ticket_id": ticket.id, "level": str(ticket.level)},
    )

    return ticket


# --- Ticket-Kommentare (Chat) ---


@router.get("/{ticket_id}/comments", response_model=list[TicketCommentResponse])
async def list_comments(
    ticket_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Alle Kommentare eines Tickets abrufen."""
    # Berechtigung prüfen
    ticket_result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = ticket_result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    # Ersteller, Super Admin oder ticket.view in der Ticket-Org
    if (
        user.global_role != GlobalRole.SUPER_ADMIN
        and ticket.user_id != user.id
        and not await _has_org_ticket_perm(db, user, ticket.org_id, "ticket.view")
    ):
        raise PermissionDeniedError("Kein Zugriff auf dieses Ticket")

    # Kommentare laden (mit User-Info)
    result = await db.execute(
        select(TicketComment, User.username)
        .join(User, TicketComment.user_id == User.id)
        .where(TicketComment.ticket_id == ticket_id)
        .order_by(TicketComment.created_at.asc())
    )

    comments = []
    for row in result.all():
        comment = row[0]
        comments.append({
            "id": comment.id,
            "ticket_id": comment.ticket_id,
            "user_id": comment.user_id,
            "content": comment.content,
            "is_admin": comment.is_admin,
            "created_at": comment.created_at,
            "username": row[1],
        })

    return comments


@router.post("/{ticket_id}/comments", response_model=TicketCommentResponse, status_code=201)
async def create_comment(
    ticket_id: int,
    data: TicketCommentCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Neuen Kommentar zu einem Ticket hinzufügen."""
    # Ticket existiert prüfen
    ticket_result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = ticket_result.scalar_one_or_none()

    if ticket is None:
        raise NotFoundError("Ticket", ticket_id)

    # Ersteller, Super Admin oder ticket.reply in der Ticket-Org
    if (
        user.global_role != GlobalRole.SUPER_ADMIN
        and ticket.user_id != user.id
        and not await _has_org_ticket_perm(db, user, ticket.org_id, "ticket.reply")
    ):
        raise PermissionDeniedError("Kein Zugriff auf dieses Ticket")

    # is_admin Flag setzen (nur Super Admin/Super Mod)
    is_admin = user.global_role in (GlobalRole.SUPER_ADMIN, GlobalRole.SUPER_MOD)

    comment = TicketComment(
        ticket_id=ticket_id,
        user_id=user.id,
        content=data.content,
        is_admin=is_admin,
    )
    db.add(comment)
    await db.flush()
    await db.refresh(comment)

    # Live an alle, die dieses Ticket gerade offen haben.
    events.publish(
        topic_ticket(ticket_id),
        "ticket.message",
        {
            "id": comment.id,
            "ticket_id": ticket_id,
            "user_id": user.id,
            "username": user.username,
            "content": comment.content,
            "is_admin": is_admin,
            "created_at": (
                comment.created_at.isoformat() if comment.created_at else None
            ),
        },
    )

    # Wer das Ticket gerade nicht offen hat, bekommt eine Benachrichtigung.
    # Nur an die Gegenseite — auf die eigene Antwort muss niemand hingewiesen
    # werden.
    if ticket.user_id != user.id:
        await create_notification(
            db,
            user_id=ticket.user_id,
            type="ticket_reply",
            title="Neue Antwort auf dein Ticket",
            message=f"{user.username} hat auf „{ticket.title}“ geantwortet.",
            data={"ticket_id": ticket_id},
        )

    # Activity Log
    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.comment.create",
        target_type="ticket_comment",
        target_id=comment.id,
        target_name=f"Ticket #{ticket_id}",
        details={"is_admin": is_admin},
    )

    # Mit Benutzername wie in der Liste: das Frontend hängt die Antwort direkt
    # an, statt alle Kommentare neu zu laden.
    return {
        **TicketCommentResponse.model_validate(comment).model_dump(),
        "username": user.username,
    }


@router.delete("/{ticket_id}/comments/{comment_id}", status_code=204)
async def delete_comment(
    ticket_id: int,
    comment_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Kommentar löschen (nur Autor oder Super Admin)."""
    # Kommentar laden
    result = await db.execute(
        select(TicketComment).where(TicketComment.id == comment_id)
    )
    comment = result.scalar_one_or_none()

    if comment is None:
        raise NotFoundError("Kommentar", comment_id)

    # Berechtigung prüfen: Autor oder Super Admin
    if user.global_role != GlobalRole.SUPER_ADMIN and comment.user_id != user.id:
        raise PermissionDeniedError("Nur Autor oder Super Admin kann Kommentare löschen")

    await db.delete(comment)
    await db.flush()

    # Activity Log
    await log_activity(
        db=db,
        user_id=user.id,
        action="ticket.comment.delete",
        target_type="ticket_comment",
        target_id=comment_id,
        target_name=f"Ticket #{ticket_id}",
        details={"deleted_by": user.username},
    )
