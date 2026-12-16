"""Add ticket kind column (bug/feature_request/question).

Fuegt die Spalte `tickets.kind` mit Default 'bug' hinzu. Haengt am aktuellen
DB-Head (0003_add_ticket_comments). Der parallele Branch
`0003 = increase_correlation_id_length` bleibt unverknuepft — dort
existiert eine Altlast (DROP TABLE mods), die separat behandelt werden muss.

Revision ID: 0004_add_ticket_kind
Revises: 0003_add_ticket_comments
Create Date: 2026-05-01
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004_add_ticket_kind'
down_revision: Union[str, Sequence[str], None] = '0003_add_ticket_comments'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Spalte als VARCHAR (analog zu status/priority im Bestand). SQLAlchemys
    # StrEnum-Mapping funktioniert mit String-Spalten zuverlaessig, mit
    # MySQL-ENUM hingegen versucht es Namen statt Werte zu matchen.
    # SQLAlchemys Mapped[StrEnum] schreibt/erwartet den Enum-NAMEN (Grossbuchstaben),
    # nicht den value. Daher hier 'BUG' (entspricht TicketKind.BUG.name) — analog
    # zu den bestehenden Spalten status/priority (RESOLVED/MEDIUM in der DB).
    op.add_column(
        'tickets',
        sa.Column(
            'kind',
            sa.String(length=30),
            nullable=False,
            server_default='BUG',
        ),
    )


def downgrade() -> None:
    op.drop_column('tickets', 'kind')
