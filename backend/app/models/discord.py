"""Discord-Anbindung: Guild-Bindung pro Org und Rollen-Mapping.

Entwurfsentscheidungen (2026-07-25):

- **Die Bindung entsteht ausschließlich aus dem Bot-Invite-Redirect.** Discord
  liefert die `guild_id` selbst zurück und lässt den Invite-Flow nur zu, wenn
  die handelnde Person im Ziel-Server das Recht „Server verwalten" hat. Es gibt
  deshalb bewusst **keinen** Endpunkt, der eine manuell eingetippte Guild-ID
  annimmt — Guild-IDs sind nicht geheim, und ohne diese Absicherung könnte
  jemand einen fremden Discord-Server an seine eigene Org hängen und dessen
  Mitglieder ungefragt einsammeln.
- **N:M ist erlaubt.** Derselbe Guild darf an mehrere Orgs gebunden sein, und
  eine Org darf mehrere Guilds binden. Die Mappings sind pro Bindung getrennt,
  ein Konflikt kann deshalb nicht entstehen: Discord-Rolle X kann in Org A auf
  `admin` und in Org B auf `member` zeigen. Der Bot muss nur einmal im Server
  sein.
- **Discord-Snowflakes sind 64-Bit-Zahlen, werden aber als String geführt.**
  JavaScript verliert bei >2^53 Präzision, und die Discord-API liefert sie
  selbst als String. VARCHAR(32) ist reichlich (aktuell 18-19 Stellen).
"""

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, String, UniqueConstraint, Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class OrgDiscordGuild(Base):
    """Ein an eine Org gebundener Discord-Server."""

    __tablename__ = "org_discord_guilds"
    __table_args__ = (
        # Dieselbe Org darf denselben Guild nicht doppelt binden. Über Orgs
        # hinweg ist Mehrfachbindung ausdrücklich erlaubt (siehe Modulkopf).
        UniqueConstraint("org_id", "guild_id", name="uq_org_discord_guild"),
        Index("idx_org_discord_guilds_org", "org_id"),
        # Für den Login-Sync: „welche Bindungen betreffen diesen Guild".
        Index("idx_org_discord_guilds_guild", "guild_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    guild_id: Mapped[str] = mapped_column(String(32), nullable=False)
    guild_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    guild_icon: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Wer die Bindung hergestellt hat (Audit-Spur; SET NULL, damit das Löschen
    # eines Users die Bindung nicht mitreißt).
    connected_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # Schalter pro Bindung: aus = Mappings bleiben gespeichert, wirken aber
    # nicht. Nützlich zum Stilllegen ohne Datenverlust.
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    last_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Letzter Fehler der Discord-Abfrage (z. B. Bot aus dem Server entfernt),
    # damit die UI erklären kann, warum kein Sync mehr läuft.
    last_sync_error: Mapped[str | None] = mapped_column(String(300), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    organization: Mapped["Organization"] = relationship()  # noqa: F821
    role_maps: Mapped[list["OrgDiscordRoleMap"]] = relationship(
        back_populates="guild_link",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class OrgDiscordRoleMap(Base):
    """Zuordnung Discord-Rolle -> NexusPanel-Org-Rolle innerhalb einer Bindung."""

    __tablename__ = "org_discord_role_maps"
    __table_args__ = (
        # Eine Discord-Rolle zeigt pro Bindung auf genau eine NP-Rolle.
        UniqueConstraint("guild_link_id", "discord_role_id", name="uq_discord_role_map"),
        Index("idx_discord_role_maps_link", "guild_link_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    guild_link_id: Mapped[int] = mapped_column(
        ForeignKey("org_discord_guilds.id", ondelete="CASCADE"), nullable=False
    )
    discord_role_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # Name nur zur Anzeige (Discord ist die Quelle). Wird beim Speichern
    # mitgeschrieben, damit die UI auch dann etwas anzeigen kann, wenn die
    # Discord-Abfrage gerade scheitert.
    discord_role_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # RESTRICT: eine NP-Rolle, auf die ein Mapping zeigt, darf nicht still
    # weggelöscht werden — sonst zeigt der Sync ins Leere.
    org_role_id: Mapped[int] = mapped_column(
        ForeignKey("org_roles.id", ondelete="RESTRICT"), nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    guild_link: Mapped[OrgDiscordGuild] = relationship(back_populates="role_maps")
    org_role: Mapped["OrgRole"] = relationship(lazy="selectin")  # noqa: F821
