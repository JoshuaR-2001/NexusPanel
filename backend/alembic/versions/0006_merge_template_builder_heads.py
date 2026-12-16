"""Merge der zwei offenen Heads (0003 + 0005_add_runner_tables) vor der Template-Builder-Migration.

Eine reine Merge-Migration ohne Schema-Änderung. Vereinheitlicht die zwei
Branches:
- 0003 (correlation_id-Erweiterung, Altlast aus dem Tickets-Merge)
- 0005_add_runner_tables (Runner-Tabellen)

So kann 0007 sauber an einem einzigen Head ansetzen.

Revision ID: 0006_merge_template_builder_heads
Revises: 0003, 0005_add_runner_tables
Create Date: 2026-05-08
"""

from typing import Sequence, Union


revision: str = "0006_merge_template_builder_heads"
down_revision: Union[str, Sequence[str], None] = ("0003", "0005_add_runner_tables")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge-Migration — keine Schema-Änderung."""
    pass


def downgrade() -> None:
    """Merge-Migration — keine Schema-Änderung."""
    pass
