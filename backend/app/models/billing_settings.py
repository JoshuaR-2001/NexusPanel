"""Billing-Preiskonfiguration und Settings."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Float, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.organization import Organization


class BillingSettings(Base):
    """Globale Billing-Einstellungen (Super Admin)."""

    __tablename__ = "billing_settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # Preise pro Komponente und STUNDE (seit 2026-07-18).
    # Die alten Tagespreis-Spalten (price_per_ram_gb usw.) existieren noch
    # in der DB, werden aber nicht mehr gemappt — Migration rechnete /24 um.
    price_per_ram_gb_hour: Mapped[float] = mapped_column(Float, nullable=False, default=0.001)
    price_per_cpu_core_hour: Mapped[float] = mapped_column(Float, nullable=False, default=0.001)
    price_per_container_hour: Mapped[float] = mapped_column(Float, nullable=False, default=0.004)

    # Limits (Deckelung weiterhin pro Tag)
    min_price_per_day: Mapped[float] = mapped_column(Float, nullable=False, default=0.50)
    max_price_per_day: Mapped[float] = mapped_column(Float, nullable=False, default=20.00)

    # Globaler Rabatt in %
    global_discount_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Umsatzsteuer in % (DE-Standard 19 %)
    vat_percent: Mapped[float] = mapped_column(Float, nullable=False, default=19.0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class OrgBillingSettings(Base):
    """Org-spezifische Billing-Einstellungen (überschreiben globale)."""

    __tablename__ = "org_billing_settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True
    )

    # Org-spezifische Stundenpreise (optional - leer = globale Preise benutzen)
    price_per_ram_gb_hour: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    price_per_cpu_core_hour: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    price_per_container_hour: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)

    # Org-spezifisches Limit (optional)
    min_price_per_day: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    max_price_per_day: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)

    # Org-spezifischer Rabatt in %
    discount_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Org-spezifische USt in % (None = globalen Wert nutzen)
    vat_percent: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Beziehung
    organization: Mapped["Organization"] = relationship(
        back_populates="billing_settings",
        single_parent=True
    )
