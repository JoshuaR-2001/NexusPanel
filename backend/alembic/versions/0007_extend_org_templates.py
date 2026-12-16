"""Erweitert org_templates für den Template-Builder (ADR 0002, Phase 1).

Neue Spalten (alle nullable außer visibility/version/image_source —
diese haben einen sicheren Server-Default, sodass Bestandszeilen nicht
manuell migriert werden müssen):

- category, icon, visibility, beta
- image_source, dockerfile, build_context_path, built_image_tag
- ports, files_root, command_template, run_mode
- tabs, actions
- player_list_config, console_config, mods_config
- version, updated_at

Außerdem wird ``created_by`` von NOT NULL auf NULLable gelockert, damit
System-Templates (per YAML-Seed angelegt) ohne User-Bezug existieren
können.

Revision ID: 0007_extend_org_templates
Revises: 0006_merge_template_builder_heads
Create Date: 2026-05-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_extend_org_templates"
down_revision: Union[str, Sequence[str], None] = "0006_merge_template_builder_heads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(bind, table: str, column: str) -> bool:
    """Defensive Helper — prüft, ob eine Spalte schon existiert.

    Verhindert Fehler, falls die Migration auf einer bereits manuell
    gepatchten DB läuft (beispielsweise nach Schema-Reset durch
    ``db_migrate.py``).
    """
    inspector = sa.inspect(bind)
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    bind = op.get_bind()

    new_cols = [
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column("icon", sa.String(length=120), nullable=True),
        sa.Column(
            "visibility",
            sa.String(length=20),
            nullable=False,
            server_default="private",
        ),
        sa.Column(
            "beta",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "image_source",
            sa.String(length=20),
            nullable=False,
            server_default="registry",
        ),
        sa.Column("dockerfile", sa.Text(), nullable=True),
        sa.Column("build_context_path", sa.String(length=500), nullable=True),
        sa.Column("built_image_tag", sa.String(length=300), nullable=True),
        sa.Column("ports", sa.JSON(), nullable=True),
        sa.Column("files_root", sa.String(length=300), nullable=True),
        sa.Column("command_template", sa.Text(), nullable=True),
        sa.Column("run_mode", sa.String(length=20), nullable=True),
        sa.Column("tabs", sa.JSON(), nullable=True),
        sa.Column("actions", sa.JSON(), nullable=True),
        sa.Column("player_list_config", sa.JSON(), nullable=True),
        sa.Column("console_config", sa.JSON(), nullable=True),
        sa.Column("mods_config", sa.JSON(), nullable=True),
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    ]
    for col in new_cols:
        if not _column_exists(bind, "org_templates", col.name):
            op.add_column("org_templates", col)

    # created_by lockern: System-Templates (YAML-Seed) haben keinen User
    op.alter_column(
        "org_templates",
        "created_by",
        existing_type=sa.Integer(),
        nullable=True,
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.alter_column(
        "org_templates",
        "created_by",
        existing_type=sa.Integer(),
        nullable=False,
    )

    drop_cols = [
        "updated_at",
        "version",
        "mods_config",
        "console_config",
        "player_list_config",
        "actions",
        "tabs",
        "run_mode",
        "command_template",
        "files_root",
        "ports",
        "built_image_tag",
        "build_context_path",
        "dockerfile",
        "image_source",
        "beta",
        "visibility",
        "icon",
        "category",
    ]
    for col in drop_cols:
        if _column_exists(bind, "org_templates", col):
            op.drop_column("org_templates", col)
