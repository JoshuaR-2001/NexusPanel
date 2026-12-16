"""Service für Org-Rollen (neues System, April 2026)."""

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import (
    SYSTEM_ROLES, TEMPLATE_ROLES, all_default_roles,
    SYSTEM_ROLE_OWNER, RoleDefinition,
)
from app.models.organization import OrgMembership
from app.models.org_role import OrgRole, OrgRolePermission, OrgRoleKind
from app.models.user import User


async def get_org_owner_user_id(db: AsyncSession, org_id: int) -> int | None:
    """Liefert die User-ID des Mitglieds mit Org-Rolle 'owner'.

    Falls mehrere Owner existieren, wird das aelteste Mitglied (joined_at)
    zurueckgegeben — das ist in der Regel der Org-Ersteller. Falls keine
    Owner-Membership existiert (theoretisch unmoeglich, aber tolerant
    behandeln), wird None zurueckgegeben.
    """
    result = await db.execute(
        select(OrgMembership.user_id)
        .join(OrgRole, OrgRole.id == OrgMembership.role_id)
        .where(OrgMembership.org_id == org_id, OrgRole.slug == SYSTEM_ROLE_OWNER)
        .order_by(OrgMembership.joined_at.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


class RoleService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ---------- Defaults / Seed ----------

    async def ensure_default_roles(self, org_id: int) -> None:
        """Stellt sicher, dass System- und Template-Rollen für diese Org existieren.

        Idempotent: Bestehende Rollen werden nicht überschrieben. System-Rollen-
        Permissions werden bei Aufruf aktualisiert (sync), Template-Rollen werden
        nur beim ersten Mal angelegt.
        """
        existing = await self.db.execute(
            select(OrgRole).where(OrgRole.org_id == org_id)
        )
        existing_by_slug = {r.slug: r for r in existing.scalars().all()}

        for definition in all_default_roles():
            if definition.slug in existing_by_slug:
                role = existing_by_slug[definition.slug]
                # System-Rollen: Permissions immer auf Definition syncen
                if definition.kind == OrgRoleKind.SYSTEM.value:
                    await self._sync_permissions(role.id, list(definition.permissions))
                    role.kind = OrgRoleKind.SYSTEM.value
                    role.rank = definition.rank
                    role.color = definition.color
                    role.description = definition.description
                continue
            # Neu anlegen
            role = OrgRole(
                org_id=org_id,
                slug=definition.slug,
                name=definition.name,
                description=definition.description,
                kind=definition.kind,
                rank=definition.rank,
                color=definition.color,
                is_custom=(definition.kind != OrgRoleKind.SYSTEM.value),
            )
            self.db.add(role)
            await self.db.flush()
            for perm in definition.permissions:
                self.db.add(OrgRolePermission(role_id=role.id, permission=perm))
        await self.db.flush()

    async def _sync_permissions(self, role_id: int, permissions: list[str]) -> None:
        await self.db.execute(
            OrgRolePermission.__table__.delete().where(
                OrgRolePermission.__table__.c.role_id == role_id
            )
        )
        for perm in permissions:
            self.db.add(OrgRolePermission(role_id=role_id, permission=perm))
        await self.db.flush()

    async def get_role_by_slug(self, org_id: int, slug: str) -> OrgRole | None:
        result = await self.db.execute(
            select(OrgRole).where(OrgRole.org_id == org_id, OrgRole.slug == slug)
        )
        return result.scalar_one_or_none()

    # ---------- Reads ----------

    async def get_all_roles(self, org_id: int) -> list[OrgRole]:
        result = await self.db.execute(
            select(OrgRole)
            .where(OrgRole.org_id == org_id)
            .options(selectinload(OrgRole.permissions))
            .order_by(OrgRole.rank.desc(), OrgRole.name)
        )
        return list(result.scalars().all())

    async def get_role(self, role_id: int) -> OrgRole:
        result = await self.db.execute(
            select(OrgRole).where(OrgRole.id == role_id)
            .options(selectinload(OrgRole.permissions))
        )
        role = result.scalar_one_or_none()
        if role is None:
            raise NotFoundError("Rolle", role_id)
        return role

    async def get_role_in_org(self, org_id: int, role_id: int) -> OrgRole:
        """Rolle laden und dabei die Org-Zugehörigkeit erzwingen (K2).

        `get_role` filtert bewusst NICHT nach `org_id` (interne Aufrufe im
        selben Org-Kontext). Für jede API-getriebene Sicherheitsentscheidung
        muss aber die Pfad-`org_id` mitgeprüft werden, sonst lässt sich über
        eine geratene, fortlaufende `role_id` die Rolle einer fremden
        Organisation lesen, ändern oder löschen.
        """
        result = await self.db.execute(
            select(OrgRole).where(OrgRole.id == role_id, OrgRole.org_id == org_id)
            .options(selectinload(OrgRole.permissions))
        )
        role = result.scalar_one_or_none()
        if role is None:
            raise NotFoundError("Rolle", role_id)
        return role

    async def get_role_member_count(self, role_id: int) -> int:
        result = await self.db.execute(
            select(func.count()).select_from(OrgMembership).where(
                OrgMembership.role_id == role_id,
            )
        )
        return result.scalar() or 0

    async def get_role_member_counts(self, role_ids: list[int]) -> dict[int, int]:
        """Mitgliederzahl mehrerer Rollen in einer gruppierten Abfrage."""
        if not role_ids:
            return {}
        result = await self.db.execute(
            select(OrgMembership.role_id, func.count())
            .where(OrgMembership.role_id.in_(role_ids))
            .group_by(OrgMembership.role_id)
        )
        return {role_id: count for role_id, count in result.all()}

    # ---------- Writes ----------

    async def create_role(
        self, org_id: int, slug: str, name: str,
        permissions: list[str], description: str | None = None,
        color: str | None = None, rank: int = 30,
    ) -> OrgRole:
        # Slug eindeutig?
        existing = await self.db.execute(
            select(OrgRole).where(OrgRole.org_id == org_id, OrgRole.slug == slug)
        )
        if existing.scalar_one_or_none() is not None:
            raise PermissionDeniedError(f"Rolle mit slug '{slug}' existiert bereits")

        role = OrgRole(
            org_id=org_id, slug=slug, name=name,
            description=description, color=color, rank=rank,
            kind=OrgRoleKind.CUSTOM.value, is_custom=True,
        )
        self.db.add(role)
        await self.db.flush()
        for perm in permissions:
            self.db.add(OrgRolePermission(role_id=role.id, permission=perm))
        await self.db.flush()
        return role

    async def update_role(
        self, org_id: int, role_id: int, name: str | None = None,
        description: str | None = None, color: str | None = None,
        rank: int | None = None,
    ) -> OrgRole:
        role = await self.get_role_in_org(org_id, role_id)
        if role.kind == OrgRoleKind.SYSTEM.value:
            raise PermissionDeniedError("System-Rollen können nicht bearbeitet werden")

        # Sobald eine Template-Rolle editiert wird, wird sie zu custom
        if role.kind == OrgRoleKind.TEMPLATE.value:
            role.kind = OrgRoleKind.CUSTOM.value

        if name is not None:
            role.name = name
        if description is not None:
            role.description = description
        if color is not None:
            role.color = color
        if rank is not None:
            role.rank = rank
        await self.db.flush()
        return role

    async def set_permissions(self, org_id: int, role_id: int, permissions: list[str]) -> OrgRole:
        role = await self.get_role_in_org(org_id, role_id)
        if role.kind == OrgRoleKind.SYSTEM.value:
            raise PermissionDeniedError("System-Rollen-Permissions können nicht geändert werden")
        if role.kind == OrgRoleKind.TEMPLATE.value:
            role.kind = OrgRoleKind.CUSTOM.value
        await self._sync_permissions(role_id, permissions)
        return role

    async def delete_role(self, org_id: int, role_id: int) -> None:
        role = await self.get_role_in_org(org_id, role_id)
        if role.kind == OrgRoleKind.SYSTEM.value:
            raise PermissionDeniedError("System-Rollen können nicht gelöscht werden")
        # Mitglieder?
        members = await self.db.execute(
            select(OrgMembership).where(OrgMembership.role_id == role_id)
        )
        if members.scalars().first() is not None:
            raise PermissionDeniedError("Rolle ist noch zugewiesen und kann nicht gelöscht werden")
        await self.db.delete(role)
        await self.db.flush()

    async def assign_role_to_member(
        self, org_id: int, membership_id: int, role_id: int,
    ) -> OrgMembership:
        role = await self.get_role(role_id)
        if role.org_id != org_id:
            raise PermissionDeniedError("Rolle gehört nicht zu dieser Organisation")

        result = await self.db.execute(
            select(OrgMembership).where(
                OrgMembership.id == membership_id,
                OrgMembership.org_id == org_id,
            )
        )
        membership = result.scalar_one_or_none()
        if membership is None:
            raise NotFoundError("Mitgliedschaft", membership_id)

        # Owner-Schutz: Letzten Owner nicht degradieren
        old_role = await self.get_role(membership.role_id)
        if old_role.slug == SYSTEM_ROLE_OWNER and role.slug != SYSTEM_ROLE_OWNER:
            owner_count = await self.db.execute(
                select(func.count()).select_from(OrgMembership)
                .join(OrgRole, OrgRole.id == OrgMembership.role_id)
                .where(OrgMembership.org_id == org_id, OrgRole.slug == SYSTEM_ROLE_OWNER)
            )
            if (owner_count.scalar() or 0) <= 1:
                raise PermissionDeniedError("Der letzte Owner kann nicht degradiert werden")

        membership.role_id = role_id
        await self.db.flush()
        return membership

    # ---------- Member-Permissions ----------

    async def get_member_permissions(self, user_id: int, org_id: int) -> list[str]:
        """Permissions eines Members in dieser Org als flache Liste."""
        result = await self.db.execute(
            select(OrgMembership).where(
                OrgMembership.user_id == user_id,
                OrgMembership.org_id == org_id,
            )
        )
        membership = result.scalar_one_or_none()
        if membership is None:
            return []
        role = await self.get_role(membership.role_id)
        return [p.permission for p in role.permissions]
