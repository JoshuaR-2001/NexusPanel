"""Add tickets system for error reports and support requests.

Revision ID: 0002_add_tickets
Revises: 0001_add_custom_roles
Create Date: 2026-04-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from datetime import datetime, timezone


# revision identifiers, used by Alembic.
revision: str = '0002_add_tickets'
down_revision: Union[str, None] = '0001_add_custom_roles'
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # 1. Tabelle tickets erstellen
    op.create_table(
        'tickets',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('org_id', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('correlation_id', sa.String(length=100), nullable=True),
        sa.Column('page_url', sa.String(length=500), nullable=True),
        sa.Column('browser_info', sa.String(length=200), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False, default='open'),
        sa.Column('priority', sa.String(length=20), nullable=False, default='medium'),
        sa.Column('logs_json', sa.Text(), nullable=True),
        sa.Column('admin_comment', sa.Text(), nullable=True),
        sa.Column('resolved_by', sa.Integer(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['resolved_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )

    # 2. Indizes für schnelle Abfragen
    op.create_index('idx_user_status', 'tickets', ['user_id', 'status'])
    op.create_index('idx_created', 'tickets', ['created_at'])
    op.create_index('idx_correlation', 'tickets', ['correlation_id'])


def downgrade() -> None:
    # 1. Indizes entfernen
    op.drop_index('idx_correlation', 'tickets')
    op.drop_index('idx_created', 'tickets')
    op.drop_index('idx_user_status', 'tickets')

    # 2. Tabelle löschen
    op.drop_table('tickets')
