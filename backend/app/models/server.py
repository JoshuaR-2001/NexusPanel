"""Server-Modell (Game Server Container)."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Server(Base):
    __tablename__ = "servers"
    __table_args__ = (
        # Index für FK org_id
        Index("idx_org_id", "org_id"),
        # M6: UNIQUE-Constraint auf `domain`. Verhindert die Race, dass zwei
        # parallel laufende Create-Requests einen freien Slot erwischen
        # (Applikations-Check "Domain existiert schon?" + Insert ohne Lock)
        # und dieselbe Subdomain doppelt vergeben wird. NULL-Domains bleiben
        # erlaubt (MySQL zählt NULLs im UNIQUE-Index nicht als Kollision).
        UniqueConstraint("domain", name="uq_servers_domain"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    template_name: Mapped[str] = mapped_column(String(100), nullable=False)

    # Node, auf dem der Container läuft. NULL = lokaler Node (Bestand vor dem
    # Multi-Node-Umbau; wird beim Start auf den lokalen Node nachgetragen).
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=True)

    # Docker
    container_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="stopped")  # running, stopped, error, creating, migrating, starting, stopping, restarting, unreachable

    # Ressourcen
    cpu_limit: Mapped[int] = mapped_column(Integer, default=1)  # CPU-Kerne
    ram_limit_mb: Mapped[int] = mapped_column(Integer, default=2048)

    # Netzwerk
    port_mappings: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Spiel-Konfiguration als JSON
    game_config: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Beziehungen
    organization: Mapped["Organization"] = relationship(back_populates="servers")  # noqa: F821
