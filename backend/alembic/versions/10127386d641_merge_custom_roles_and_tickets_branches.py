"""Merge custom roles and tickets branches

Revision ID: 10127386d641
Revises: 0002_add_tickets, 146c1cfaf800
Create Date: 2026-04-19 21:40:57.515538
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Revision-Identifier
revision: str = '10127386d641'
down_revision: Union[str, None] = ('0002_add_tickets', '146c1cfaf800')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
