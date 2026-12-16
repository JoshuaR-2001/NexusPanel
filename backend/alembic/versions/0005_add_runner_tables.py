"""Add runner tables (runner_files, runner_envs, runner_configs).

Drei Tabellen für den python_runner-Template (siehe app/models/runner.py).
Haengt am Haupt-Branch 0004_add_ticket_kind. Der parallele Altlast-Branch
0003_increase_correlation_id_length bleibt unverknuepft (analog zu 0004).

Revision ID: 0005_add_runner_tables
Revises: 0004_add_ticket_kind
Create Date: 2026-05-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005_add_runner_tables'
down_revision: Union[str, Sequence[str], None] = '0004_add_ticket_kind'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # runner_files: Code-Dateien (Source-of-Truth in der DB)
    op.create_table(
        'runner_files',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('1')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['server_id'], ['servers.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('server_id', 'name', name='uq_runner_files_server_name'),
    )
    op.create_index('ix_runner_files_server_id', 'runner_files', ['server_id'])

    # runner_envs: Key/Value-Variablen, optional als Secret markiert
    op.create_table(
        'runner_envs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=255), nullable=False),
        sa.Column('value', sa.Text(), nullable=False),
        sa.Column('is_secret', sa.Boolean(), nullable=False, server_default=sa.text('0')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['server_id'], ['servers.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('server_id', 'key', name='uq_runner_envs_server_key'),
    )
    op.create_index('ix_runner_envs_server_id', 'runner_envs', ['server_id'])

    # runner_configs: 1:1-Konfiguration pro Runner-Server
    op.create_table(
        'runner_configs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('entrypoint', sa.String(length=255), nullable=False, server_default='main.py'),
        sa.Column('run_mode', sa.String(length=20), nullable=False, server_default='daemon'),
        sa.Column('auto_restart', sa.Boolean(), nullable=False, server_default=sa.text('1')),
        sa.Column('webhook_port', sa.Integer(), nullable=False, server_default='8000'),
        sa.Column('pip_install', sa.Boolean(), nullable=False, server_default=sa.text('1')),
        sa.Column('webhook_subdomain_token', sa.String(length=32), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['server_id'], ['servers.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('server_id', name='uq_runner_configs_server'),
    )
    op.create_index('ix_runner_configs_server_id', 'runner_configs', ['server_id'])


def downgrade() -> None:
    op.drop_index('ix_runner_configs_server_id', table_name='runner_configs')
    op.drop_table('runner_configs')
    op.drop_index('ix_runner_envs_server_id', table_name='runner_envs')
    op.drop_table('runner_envs')
    op.drop_index('ix_runner_files_server_id', table_name='runner_files')
    op.drop_table('runner_files')
