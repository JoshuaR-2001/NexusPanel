"""Add custom roles system for organizations.

Revision ID: 0001_add_custom_roles
Revises: 0000_remove_template_v2
Create Date: 2026-04-13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from datetime import datetime, timezone


# revision identifiers, used by Alembic.
revision: str = '0001_add_custom_roles'
down_revision: Union[str, None] = '0000_remove_template_v2'
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # 1. Tabelle org_roles erstellen
    op.create_table(
        'org_roles',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=50), nullable=False),
        sa.Column('description', sa.String(length=200), nullable=True),
        sa.Column('is_custom', sa.Boolean(), default=True, nullable=False),
        sa.Column('color', sa.String(length=7), nullable=True),  # Hex-Color #RRGGBB
        sa.Column('created_at', sa.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('org_id', 'name', name='uq_org_role_name'),
    )
    op.create_index('idx_org_roles_org_id', 'org_roles', ['org_id'])

    # 2. Tabelle org_role_permissions erstellen
    op.create_table(
        'org_role_permissions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('role_id', sa.Integer(), nullable=False),
        sa.Column('permission', sa.String(length=50), nullable=False),
        sa.ForeignKeyConstraint(['role_id'], ['org_roles.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('role_id', 'permission', name='uq_role_permission'),
    )
    op.create_index('idx_role_permissions_role_id', 'org_role_permissions', ['role_id'])

    # 3. Neue Spalte is_owner zu org_memberships hinzufügen
    op.add_column('org_memberships', sa.Column('is_owner', sa.Boolean(), default=False, nullable=False))

    # 4. Neue Spalte role_id zu org_memberships hinzufügen (wird später FK)
    op.add_column('org_memberships', sa.Column('role_id', sa.Integer(), nullable=True))

    # 5. Bestehende Owner markieren (role='owner' → is_owner=True)
    op.execute("""
        UPDATE org_memberships
        SET is_owner = TRUE
        WHERE role = 'owner'
    """)

    # 6. Systemrollen für jede existierende Organisation erstellen
    # Zuerst alle Orgs laden
    conn = op.get_bind()
    result = conn.execute(sa.text("SELECT id, name FROM organizations"))
    orgs = result.fetchall()

    for org_id, org_name in orgs:
        # Owner-Rolle
        owner_result = conn.execute(sa.text("""
            INSERT INTO org_roles (org_id, name, description, is_custom, color, created_at)
            VALUES (:org_id, 'Owner', 'Vollzugriff auf die Organisation', FALSE, '#FFD700', :now)
            RETURNING id
        """), {'org_id': org_id, 'now': datetime.now(timezone.utc)})
        owner_role_id = owner_result.scalar()

        # Admin-Rolle
        admin_result = conn.execute(sa.text("""
            INSERT INTO org_roles (org_id, name, description, is_custom, color, created_at)
            VALUES (:org_id, 'Admin', 'Kann Server und Mitglieder verwalten', FALSE, '#FF6B6B', :now)
            RETURNING id
        """), {'org_id': org_id, 'now': datetime.now(timezone.utc)})
        admin_role_id = admin_result.scalar()

        # Member-Rolle
        member_result = conn.execute(sa.text("""
            INSERT INTO org_roles (org_id, name, description, is_custom, color, created_at)
            VALUES (:org_id, 'Member', 'Standard-Mitglied mit Basisrechten', FALSE, '#4ECDC4', :now)
            RETURNING id
        """), {'org_id': org_id, 'now': datetime.now(timezone.utc)})
        member_role_id = member_result.scalar()

        # Owner-Rolle Berechtigungen (alle)
        conn.execute(sa.text("""
            INSERT INTO org_role_permissions (role_id, permission)
            VALUES (:role_id, '*')
        """), {'role_id': owner_role_id})

        # Admin-Rolle Berechtigungen
        admin_permissions = [
            'server.view', 'server.create', 'server.edit', 'server.delete',
            'server.start', 'server.stop', 'server.restart', 'server.logs',
            'server.console', 'mod.manage', 'user.invite', 'user.remove',
            'user.role.assign',
        ]
        for perm in admin_permissions:
            conn.execute(sa.text("""
                INSERT INTO org_role_permissions (role_id, permission)
                VALUES (:role_id, :permission)
            """), {'role_id': admin_role_id, 'permission': perm})

        # Member-Rolle Berechtigungen
        member_permissions = [
            'server.view', 'server.start', 'server.stop', 'server.restart',
            'server.logs', 'server.console', 'mod.view',
        ]
        for perm in member_permissions:
            conn.execute(sa.text("""
                INSERT INTO org_role_permissions (role_id, permission)
                VALUES (:role_id, :permission)
            """), {'role_id': member_role_id, 'permission': perm})

    # 7. role_id für bestehende Memberships setzen (auf die passende Systemrolle)
    # Owner → Owner-Rolle, Admin → Admin-Rolle, Member → Member-Rolle
    op.execute("""
        UPDATE org_memberships om
        SET role_id = (
            SELECT r.id FROM org_roles r
            WHERE r.org_id = om.org_id
            AND r.name = om.role
            LIMIT 1
        )
        WHERE om.role IN ('owner', 'admin', 'member')
    """)

    # 8. Foreign Key für role_id hinzufügen (mit SET NULL bei Löschung)
    op.create_foreign_key(
        'fk_org_memberships_role',
        'org_memberships', 'org_roles',
        ['role_id'], ['id'],
        ondelete='SET NULL'
    )

    # 9. Alte role-Spalte behalten für Backward Compatibility (kann später entfernt werden)
    # Für jetzt lassen wir sie als Text-Feld


def downgrade() -> None:
    # 1. Foreign Key entfernen
    op.drop_constraint('fk_org_memberships_role', 'org_memberships', type_='foreignkey')

    # 2. Neue Spalten entfernen
    op.drop_column('org_memberships', 'role_id')
    op.drop_column('org_memberships', 'is_owner')

    # 3. Tabellen löschen
    op.drop_table('org_role_permissions')
    op.drop_table('org_roles')
