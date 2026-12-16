"""increase correlation_id length

Revision ID: 0003
Revises: 10127386d641
Create Date: 2026-04-20

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0003'
down_revision = '10127386d641'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Erhoehe correlation_id von VARCHAR(100) auf VARCHAR(500)."""
    op.alter_column(
        'tickets',
        'correlation_id',
        existing_type=sa.String(100),
        type_=sa.String(500),
        existing_nullable=True
    )


def downgrade() -> None:
    """Setze correlation_id zurueck auf VARCHAR(100)."""
    op.alter_column(
        'tickets',
        'correlation_id',
        existing_type=sa.String(500),
        type_=sa.String(100),
        existing_nullable=True
    )
