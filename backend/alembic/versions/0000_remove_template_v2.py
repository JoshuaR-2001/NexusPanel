"""Remove Template-Framework v2 tables and server columns.

Revision ID: 0000_remove_template_v2
Revises:
Create Date: 2026-04-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0000_remove_template_v2'
down_revision: Union[str, None] = None
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # Drop foreign key constraints first
    op.drop_constraint('servers_template_v2_id_fkey', 'servers', type_='foreignkey')

    # Drop columns from servers table
    op.drop_column('servers', 'template_v2_id')
    op.drop_column('servers', 'template_v2_version')
    op.drop_column('servers', 'field_values_json')

    # Drop template_v2_versions table
    op.drop_table('template_v2_versions')

    # Drop templates_v2 table
    op.drop_table('templates_v2')


def downgrade() -> None:
    # Recreate templates_v2 table
    op.create_table(
        'templates_v2',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('slug', sa.String(length=100), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('version', sa.String(length=20), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('icon_url', sa.String(length=500), nullable=True),
        sa.Column('tags', sa.JSON(), nullable=True),
        sa.Column('scope', sa.String(length=20), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=True),
        sa.Column('author_id', sa.Integer(), nullable=True),
        sa.Column('forked_from', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('maturity', sa.String(length=20), nullable=True),
        sa.Column('docker_json', sa.JSON(), nullable=True),
        sa.Column('config_files_json', sa.JSON(), nullable=True),
        sa.Column('fields_json', sa.JSON(), nullable=True),
        sa.Column('runtime_json', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['forked_from'], ['templates_v2.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('scope', 'org_id', 'slug', name='uq_templates_v2_scope_slug')
    )
    op.create_index('idx_slug_scope', 'templates_v2', ['slug', 'scope'], unique=False)

    # Recreate template_v2_versions table
    op.create_table(
        'template_v2_versions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('template_id', sa.Integer(), nullable=False),
        sa.Column('version', sa.String(length=20), nullable=False),
        sa.Column('snapshot_json', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['template_id'], ['templates_v2.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('template_id', 'version', name='uq_template_v2_versions')
    )

    # Add columns back to servers table
    op.add_column('servers', sa.Column('template_v2_id', sa.Integer(), nullable=True))
    op.add_column('servers', sa.Column('template_v2_version', sa.String(length=20), nullable=True))
    op.add_column('servers', sa.Column('field_values_json', sa.Text(), nullable=True))

    # Add foreign key constraint
    op.create_foreign_key('servers_template_v2_id_fkey', 'servers', 'templates_v2', ['template_v2_id'], ['id'], ondelete='SET NULL')
