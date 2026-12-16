"""Einladungen zu Organisationen (Inbox-System)."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrgInvite(Base):
    """Einladung eines Users in eine Organisation. User kann annehmen oder ablehnen."""

    __tablename__ = "org_invites"
    __table_args__ = (
        # Verhindert doppelte PENDING-Einladungen pro User+Org. Bewusst als
        # funktionaler Index statt UniqueConstraint über (user_id, org_id, status):
        # Letzterer blockierte jede zweite accepted/declined-Einladung derselben
        # User+Org-Kombination (Historie!) und ließ accept/decline mit 500
        # fehlschlagen (Fix 2026-07-25). Nicht-pending-Zeilen ergeben NULL und
        # kollidieren nie. Bestands-DBs migriert db_migrate (_INDEX_DROPS +
        # _UNIQUE_ADDITIONS); diese Definition greift bei create_all (Tests/Neu-Setup).
        Index(
            "uq_invite_pending",
            text("(CASE WHEN status = 'pending' THEN user_id END)"),
            text("(CASE WHEN status = 'pending' THEN org_id END)"),
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[int] = mapped_column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="member", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending|accepted|declined
    invited_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
