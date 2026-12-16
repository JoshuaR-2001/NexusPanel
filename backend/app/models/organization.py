"""Organisation und Mitgliedschafts-Modelle."""

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        Index("idx_slug", "slug"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)

    max_cpu_cores: Mapped[int] = mapped_column(Integer, default=4)
    max_ram_mb: Mapped[int] = mapped_column(Integer, default=8192)
    max_containers: Mapped[int] = mapped_column(Integer, default=5)
    # Backup-Kontingent je Container (nicht je Org): Summe aller abgeschlossenen
    # Backups eines Servers. 0 = unbegrenzt. Wird nach jedem Backup durchgesetzt,
    # indem die ältesten Backups desselben Servers entfernt werden.
    max_backup_gb_per_container: Mapped[int] = mapped_column(Integer, default=20)

    # Abrechnung für diese Org sichtbar/zugänglich (2026-07-25). Default True =
    # Bestandsverhalten. Aus bedeutet: der Bereich `/billing` verschwindet für
    # die Org UND der Billing-Tab im Super-Admin-Org-Detail wird ausgeblendet
    # ("beides gekoppelt"), und alle Endpunkte unter
    # `/api/orgs/{id}/billing/*` bzw. `/api/admin/orgs/{id}/invoices/*`
    # antworten mit 403 BILLING_DISABLED — sonst wäre es reine Optik.
    # Nur Super-Admin/Super-Mod darf schalten (siehe `limit_fields` in
    # api/organizations.py). WICHTIG: Der Schalter selbst liegt im Org-Modal
    # unter Super-Admin -> Organisationen, NICHT im Billing-Tab — sonst würde
    # das Abschalten den Weg zurück versperren.
    # Ausdrücklich NICHT betroffen: Usage-Sampler und Invoice-Scheduler laufen
    # weiter, es werden also weiterhin Records und Rechnungen erzeugt. Das ist
    # ein Sichtbarkeits-, kein Abrechnungsschalter.
    billing_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    billing_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    billing_settings: Mapped["OrgBillingSettings"] = relationship(  # noqa: F821
        back_populates="organization",
        cascade="all, delete-orphan",
        uselist=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    memberships: Mapped[list["OrgMembership"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    servers: Mapped[list["Server"]] = relationship(  # noqa: F821
        back_populates="organization", cascade="all, delete-orphan"
    )
    roles: Mapped[list["OrgRole"]] = relationship(  # noqa: F821
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    tickets: Mapped[list["Ticket"]] = relationship(  # noqa: F821
        back_populates="org"
    )


class OrgMembership(Base):
    """Mitgliedschaft eines Users in einer Org.

    Eine Membership hat genau eine Rolle (role_id, NOT NULL).
    Es gibt kein is_owner-Flag und kein legacy_role mehr — alles läuft über
    die zugewiesene Rolle. Owner ist die System-Rolle mit slug='owner'.
    """

    __tablename__ = "org_memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "org_id", name="uq_user_org"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(ForeignKey("org_roles.id", ondelete="RESTRICT"), nullable=False)

    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # Herkunft der Mitgliedschaft (2026-07-25). True = vom Discord-Rollen-Sync
    # angelegt. Der Sync darf ausschließlich solche Mitgliedschaften umstufen
    # oder entziehen — per Einladung entstandene Mitgliedschaften sind eine
    # bewusste menschliche Entscheidung und werden nie automatisch entfernt.
    # Ohne diese Unterscheidung würde die erste Discord-Bindung einer Org alle
    # manuell eingeladenen Mitglieder ausschließen, die nicht im Discord-Server
    # sind — ein Datenverlust-Fußangel.
    discord_managed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    user: Mapped["User"] = relationship(back_populates="memberships")  # noqa: F821
    organization: Mapped["Organization"] = relationship(back_populates="memberships")
    role: Mapped["OrgRole"] = relationship(back_populates="memberships", lazy="selectin")  # noqa: F821

    # ----- Backwards-compat Read-only Shims -----
    # Diese Properties simulieren die alten Felder aus dem Pre-2026-Schema.
    # Neue Code-Stellen sollten direkt `self.role` verwenden.
    @property
    def is_owner(self) -> bool:
        return self.role is not None and getattr(self.role, "slug", None) == "owner"

    @property
    def legacy_role(self) -> str | None:
        if self.role is None:
            return None
        slug = getattr(self.role, "slug", None)
        if slug in ("owner", "admin", "member"):
            return slug
        # Custom-Rollen erscheinen als "member" für Code, der nur Legacy kennt
        return "member"

    @property
    def assigned_role_id(self) -> int | None:
        return self.role_id
