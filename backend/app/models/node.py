"""Regionen und Nodes (Multi-Node-Betrieb).

Eine **Region** ist das, was Orgs sehen und wählen. Ein **Node** ist ein
Docker-Host in genau einer Region. Der Master selbst ist der lokale Node
(`is_local`), er wird beim Start automatisch angelegt — eine Ein-Host-
Installation hat damit genau eine Region und einen Node und verhält sich
wie vor dem Multi-Node-Umbau.
"""

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

NODE_STATUS_PENDING = "pending"    # angelegt, Slave hat sich noch nie gemeldet
NODE_STATUS_ONLINE = "online"
NODE_STATUS_OFFLINE = "offline"
NODE_STATUS_DISABLED = "disabled"  # vom Super-Admin abgeschaltet


class Region(Base):
    __tablename__ = "regions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Genau eine Region ist Standard: neue Orgs bekommen sie automatisch,
    # und ein Server ohne Regionswahl landet dort.
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    nodes: Mapped[list["Node"]] = relationship(back_populates="region")


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (Index("idx_nodes_region_id", "region_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    is_local: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=NODE_STATUS_PENDING, nullable=False)

    # WireGuard (nur entfernte Nodes)
    wg_ip: Mapped[str | None] = mapped_column(String(45), unique=True, nullable=True)
    wg_public_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    docker_port: Mapped[int] = mapped_column(Integer, default=2375, nullable=False)

    # Adresse, unter der Spieler den Node erreichen (Hostname oder IP).
    public_host: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Kapazität des Rechners. 0 = keine Obergrenze (Verhalten vor Multi-Node).
    max_cpu_cores: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_ram_mb: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    region: Mapped["Region"] = relationship(back_populates="nodes")


class OrgRegion(Base):
    """Freigabe: Org darf Region nutzen (setzt nur der Super-Admin)."""

    __tablename__ = "org_regions"
    __table_args__ = (UniqueConstraint("org_id", "region_id", name="uq_org_region"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), nullable=False)


class MigrationLeftover(Base):
    """Quell-Volume, das nach einem Umzug noch auf dem alten Node liegt.

    Bleibt als Rückversicherung einige Tage stehen und wird dann von
    `services/migration.cleanup_leftovers` entfernt.
    """

    __tablename__ = "migration_leftovers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), nullable=True)
    volume_name: Mapped[str] = mapped_column(String(255), nullable=False)
    server_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
