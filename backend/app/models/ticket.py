"""Ticket-System für Fehlerberichte und Support-Anfragen."""

from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class TicketStatus(StrEnum):
    """Status eines Tickets."""
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(StrEnum):
    """Priorität eines Tickets."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TicketKind(StrEnum):
    """Typ eines Tickets."""
    BUG = "bug"
    FEATURE_REQUEST = "feature_request"
    QUESTION = "question"


class TicketLevel(StrEnum):
    """Zuständigkeits-Ebene eines Tickets.

    ORG: Ticket wird innerhalb der Organisation bearbeitet (Owner/Admins).
    SUPER_ADMIN: Ticket richtet sich an den Betreiber — durch Eskalation
    (Org-Owner/Admin) oder weil das Ticket keiner Org zugeordnet ist.
    """
    ORG = "org"
    SUPER_ADMIN = "super_admin"


class Ticket(Base):
    """Fehlerbericht oder Support-Ticket."""

    __tablename__ = "tickets"
    __table_args__ = (
        Index("idx_user_status", "user_id", "status"),
        Index("idx_created", "created_at"),
        Index("idx_correlation", "correlation_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    org_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True
    )

    # Titel und Beschreibung
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    # Fehler-Kontext
    correlation_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    page_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    browser_info: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # Status und Priorität
    status: Mapped[TicketStatus] = mapped_column(
        default=TicketStatus.OPEN, nullable=False
    )
    priority: Mapped[TicketPriority] = mapped_column(
        default=TicketPriority.MEDIUM, nullable=False
    )
    # Typ (Bug / Feature-Request / Frage). Default Bug für Backward-Compat.
    kind: Mapped[TicketKind] = mapped_column(
        default=TicketKind.BUG, nullable=False
    )

    # Zuständigkeit: org-intern oder eskaliert an den Betreiber.
    level: Mapped[TicketLevel] = mapped_column(
        default=TicketLevel.ORG, nullable=False
    )

    # Logs als JSON-String (auto-attach beim Erstellen)
    logs_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Admin-Kommentar / Lösung
    admin_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Beziehungen
    user: Mapped["User"] = relationship(back_populates="tickets", foreign_keys=[user_id])  # noqa: F821
    org: Mapped["Organization"] = relationship(back_populates="tickets")  # noqa: F821
    resolver: Mapped["User"] = relationship(  # noqa: F821
        back_populates="resolved_tickets",
        foreign_keys=[resolved_by],
    )
    comments: Mapped[list["TicketComment"]] = relationship(  # noqa: F821
        back_populates="ticket",
        cascade="all, delete-orphan",
    )
