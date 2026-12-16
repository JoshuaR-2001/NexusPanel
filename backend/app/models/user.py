"""User-Modell mit globaler Rolle und OIDC-Verknüpfung."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Boolean, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Index für Admin-Filter (global_role, is_active)
        Index("idx_global_role_active", "global_role", "is_active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    global_role: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # OIDC-Verknüpfung
    oidc_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)

    # Discord-Verknüpfung (2026-07-25). Die Snowflake wird als String geführt —
    # Discord liefert sie selbst als String und JS verliert ab 2^53 Präzision.
    # `unique`, damit ein Discord-Account nicht auf zwei Panel-Accounts zeigen
    # kann (sonst wäre die Rollen-Zuordnung mehrdeutig).
    discord_id: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    discord_username: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # 2FA (optional)
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)

    # Token-Revocation für JWT
    current_token_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    token_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_token_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)

    # Profil
    avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # ntfy-Push (2026-08-03).
    # `ntfy_topic` ist zugleich Adresse und Geheimnis: der ntfy-Server erlaubt
    # anonymes Lesen, wer den Namen kennt, liest mit. Deshalb 32 Hex-Zeichen aus
    # `secrets` und nicht etwa der Benutzername. Nicht `unique` — ein Duplikat
    # wäre bei 128 Bit ein Zufall, den es praktisch nicht gibt, und ein
    # Unique-Index verriete beim Kollisionsfehler die Existenz eines Topics.
    ntfy_topic: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ntfy_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # JSON-Liste der Ereignisarten, die gepusht werden sollen. NULL = alle.
    ntfy_events: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Ob auch selbst ausgelöste Panel-Aktionen aufs eigene Handy sollen.
    # Default aus: wer gerade selbst auf „Neustart" gedrückt hat, weiß es schon.
    ntfy_own_actions: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Nicht gemappt: Einschränkung durch einen API-Schlüssel, pro Request von
    # `services.api_keys.authenticate_api_key` gesetzt und von
    # `core.permissions.resolve_permissions` ausgewertet. None = normale Sitzung.
    api_key_context = None

    # Beziehungen
    memberships: Mapped[list["OrgMembership"]] = relationship(  # noqa: F821
        back_populates="user", cascade="all, delete-orphan"
    )
    notifications: Mapped[list["Notification"]] = relationship(  # noqa: F821
        back_populates="user", cascade="all, delete-orphan"
    )
    tickets: Mapped[list["Ticket"]] = relationship(  # noqa: F821
        back_populates="user", foreign_keys="Ticket.user_id"
    )
    resolved_tickets: Mapped[list["Ticket"]] = relationship(  # noqa: F821
        back_populates="resolver", foreign_keys="Ticket.resolved_by"
    )
    ticket_comments: Mapped[list["TicketComment"]] = relationship(  # noqa: F821
        back_populates="user", cascade="all, delete-orphan"
    )
