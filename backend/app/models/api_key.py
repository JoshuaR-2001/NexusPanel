"""Eingeschränkte API-Schlüssel (`nxp_…`) für Skripte und Agenten.

Ein Schlüssel gehört genau einem Nutzer und handelt in dessen Namen — aber nie
mit mehr Rechten als der Nutzer selbst hat (Schnittmenge aus Rolle und Scopes,
siehe `services/api_keys.py`). Gespeichert werden nur SHA-256-Hash und der
sichtbare Präfix; der Klartext existiert ausschließlich in der Antwort auf das
Anlegen.

Org-Bindung über `api_key_orgs`: ohne Eintrag dort erreicht der Schlüssel
**keine** Org (leere Bindung heißt „nichts", nicht „alles"). Wird eine Org
gelöscht, verschwindet die Bindung per CASCADE.
"""

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        UniqueConstraint("prefix", name="uq_api_keys_prefix"),
        Index("ix_api_keys_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Sichtbarer Anfang des Schlüssels (`nxp_` + 8 Zeichen) — Lookup-Spalte und
    # Wiedererkennung in Listen/Logs. Verrät nichts über den geheimen Rest.
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    # SHA-256 (hex) des vollständigen Schlüssels. Kein bcrypt: der Schlüssel hat
    # ~238 Bit Zufall, ein langsamer Hash schützt hier nichts, kostet aber bei
    # jedem Request.
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[list] = mapped_column(JSON, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Widerruf ist weich (Zeitstempel statt DELETE), damit Listen und
    # Activity-Log den Präfix weiter zuordnen können.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship()  # noqa: F821
    orgs: Mapped[list["ApiKeyOrg"]] = relationship(
        back_populates="api_key", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def org_ids(self) -> list[int]:
        return sorted(link.org_id for link in self.orgs)


class ApiKeyOrg(Base):
    """Bindung eines Schlüssels an eine Organisation."""

    __tablename__ = "api_key_orgs"
    __table_args__ = (
        UniqueConstraint("api_key_id", "org_id", name="uq_api_key_orgs_key_org"),
        Index("ix_api_key_orgs_org_id", "org_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    api_key_id: Mapped[int] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)

    api_key: Mapped["ApiKey"] = relationship(back_populates="orgs")
