"""Add ticket_comments for chat functionality.

Revision ID: 0003_add_ticket_comments
Revises: 0002_add_tickets
Create Date: 2026-04-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from datetime import datetime, timezone


# revision identifiers, used by Alembic.
revision: str = '0003_add_ticket_comments'
down_revision: Union[str, None] = '0002_add_tickets'
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    # 1. Tabelle ticket_comments erstellen
    op.create_table(
        'ticket_comments',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('ticket_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('is_admin', sa.Boolean(), nullable=False, default=False),
        sa.Column('created_at', sa.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False),
        sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )

    # 2. Indizes für schnelle Abfragen
    op.create_index('idx_ticket_id', 'ticket_comments', ['ticket_id'])
    op.create_index('idx_created_at', 'ticket_comments', ['created_at'])


def downgrade() -> None:
    # 1. Indizes entfernen
    op.drop_index('idx_created_at', 'ticket_comments')
    op.drop_index('idx_ticket_id', 'ticket_comments')

    # 2. Tabelle löschen
    op.drop_table('ticket_comments')
