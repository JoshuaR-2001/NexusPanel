"""Benachrichtigungen für User-Profile."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, Boolean, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Notification(Base):
    """Benachrichtigung für einen User (z.B. Server-Transfer, Einladung)."""

    __tablename__ = "notifications"
    __table_args__ = (
        # Index für schnelle Abfragen nach user_id und read status
        Index("idx_user_read", "user_id", "is_read"),
        Index("idx_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Typ der Benachrichtigung
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    # Titel der Nachricht
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Nachrichtentext
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Ob die Nachricht gelesen wurde
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    # JSON-Daten für zusätzliche Informationen (z.B. transfer_server_id, org_id)
    data_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # Beziehungen
    user: Mapped["User"] = relationship(back_populates="notifications")  # noqa: F821
