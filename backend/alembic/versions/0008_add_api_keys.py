"""Add api_keys + api_key_orgs (eingeschränkte API-Schlüssel).

Zwei Tabellen für die `nxp_…`-Schlüssel (siehe app/models/api_key.py und
docs/API_KEYS.md):

- api_keys: Hash + sichtbarer Präfix, Scopes, Ablauf, letzte Nutzung, Widerruf
- api_key_orgs: Bindung an Organisationen (leer = keine Org erreichbar)

Defensiv wie 0007: Der Lifespan legt neue Tabellen per ``create_all`` schon
beim Start an. Läuft die Migration danach, überspringt sie vorhandene Tabellen
statt abzubrechen.

Revision ID: 0008_add_api_keys
Revises: 0007_extend_org_templates
Create Date: 2026-10-29
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0008_add_api_keys"
down_revision: Union[str, Sequence[str], None] = "0007_extend_org_templates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, table: str) -> bool:
    return sa.inspect(bind).has_table(table)


def upgrade() -> None:
    bind = op.get_bind()

    if not _table_exists(bind, "api_keys"):
        op.create_table(
            "api_keys",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("prefix", sa.String(length=16), nullable=False),
            sa.Column("key_hash", sa.String(length=64), nullable=False),
            sa.Column("scopes", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("prefix", name="uq_api_keys_prefix"),
        )
        op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"])

    if not _table_exists(bind, "api_key_orgs"):
        op.create_table(
            "api_key_orgs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("api_key_id", sa.Integer(), nullable=False),
            sa.Column("org_id", sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("api_key_id", "org_id", name="uq_api_key_orgs_key_org"),
        )
        op.create_index("ix_api_key_orgs_org_id", "api_key_orgs", ["org_id"])


def downgrade() -> None:
    # Indizes verschwinden mit den Tabellen. Einzeln löschen scheitert unter
    # MySQL, solange ein Fremdschlüssel den Index braucht (Fehler 1553).
    op.drop_table("api_key_orgs")
    op.drop_table("api_keys")
