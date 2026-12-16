"""Organisation Rollen-Modelle.

Neues Rollensystem (April 2026):
- Drei Arten: system (read-only), template (vorgefertigt, editierbar), custom (selbst angelegt).
- Eine Membership hat genau eine Rolle (role_id NOT NULL).
- Keine Legacy-Felder mehr (is_owner, legacy_role entfallen).
"""

from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, String, JSON,
    UniqueConstraint, Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class OrgRoleKind(StrEnum):
    SYSTEM = "system"
    TEMPLATE = "template"
    CUSTOM = "custom"


class OrgRole(Base):
    """Rolle innerhalb einer Organisation."""

    __tablename__ = "org_roles"
    __table_args__ = (
        UniqueConstraint("org_id", "slug", name="uq_org_role_slug"),
        UniqueConstraint("org_id", "name", name="uq_org_role_name"),
        Index("idx_org_roles_org_id", "org_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    slug: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default=OrgRoleKind.CUSTOM.value, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    color: Mapped[str | None] = mapped_column(String(7), nullable=True)

    # Legacy field (vor April 2026), bleibt für Rückwärtskompatibilität in der Schema-Definition,
    # wird aber von der neuen Logik nicht mehr genutzt.
    is_custom: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    organization: Mapped["Organization"] = relationship(back_populates="roles")  # noqa: F821
    permissions: Mapped[list["OrgRolePermission"]] = relationship(
        back_populates="role",
        cascade="all, delete-orphan",
    )
    memberships: Mapped[list["OrgMembership"]] = relationship(back_populates="role")  # noqa: F821

    @property
    def is_system(self) -> bool:
        return self.kind == OrgRoleKind.SYSTEM.value

    @property
    def is_editable(self) -> bool:
        return self.kind != OrgRoleKind.SYSTEM.value


class OrgRolePermission(Base):
    __tablename__ = "org_role_permissions"
    __table_args__ = (
        UniqueConstraint("role_id", "permission", name="uq_role_permission"),
        Index("idx_role_permissions_role_id", "role_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("org_roles.id", ondelete="CASCADE"), nullable=False)
    permission: Mapped[str] = mapped_column(String(64), nullable=False)

    role: Mapped[OrgRole] = relationship(back_populates="permissions")


class OrgRoleAudit(Base):
    """Audit-Log für Rollen-/Permission-Änderungen in einer Org."""

    __tablename__ = "org_role_audit"
    __table_args__ = (
        Index("idx_role_audit_org", "org_id", "created_at"),
        Index("idx_role_audit_actor", "actor_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    target_role_id: Mapped[int | None] = mapped_column(ForeignKey("org_roles.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    impersonating: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
