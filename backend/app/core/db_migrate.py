"""Idempotente Schema-Migrationen die beim Startup laufen.

Das Projekt nutzt SQLAlchemy `Base.metadata.create_all` — das erzeugt
neue Tabellen, fuegt aber **keine** Spalten zu existierenden Tabellen hinzu.
Dieser Helper schliesst die Luecke fuer Spalten-Erweiterungen.

Aufruf in `app.main.lifespan` direkt nach `create_all`.
"""

from __future__ import annotations

import os
from typing import Union
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection


def _is_sqlite(conn: Union[Connection, AsyncConnection]) -> bool:
    """Prueft ob die Verbindung SQLite nutzt."""
    return "sqlite" in str(conn.engine.url)


async def _column_exists_sqlite(conn: AsyncConnection, table: str, column: str) -> bool:
    """Prueft Spalte existenz fuer SQLite (PRAGMA table_info)."""
    result = await conn.execute(
        text(f"PRAGMA table_info({table})"),
        {},
    )
    columns = [row[1] for row in result.fetchall()]
    return column in columns


def _column_exists_sqlite_sync(conn: Connection, table: str, column: str) -> bool:
    """Prueft Spalte existenz fuer SQLite (PRAGMA table_info) - sync Version."""
    result = conn.execute(text(f"PRAGMA table_info({table})"))
    columns = [row[1] for row in result.fetchall()]
    return column in columns


async def _column_exists_mysql(conn: AsyncConnection, table: str, column: str) -> bool:
    """Prueft Spalte existenz fuer MySQL (information_schema)."""
    result = await conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    )
    return (result.scalar() or 0) > 0


def _column_exists_mysql_sync(conn: Connection, table: str, column: str) -> bool:
    """Prueft Spalte existenz fuer MySQL (information_schema) - sync Version."""
    result = conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    )
    return (result.scalar() or 0) > 0


async def _column_exists_async(conn: AsyncConnection, table: str, column: str) -> bool:
    """Prueft ob eine Spalte existiert - async Version."""
    if _is_sqlite(conn):
        return await _column_exists_sqlite(conn, table, column)
    return await _column_exists_mysql(conn, table, column)


def _column_exists_sync(conn: Connection, table: str, column: str) -> bool:
    """Prueft ob eine Spalte existiert - sync Version."""
    if _is_sqlite(conn):
        return _column_exists_sqlite_sync(conn, table, column)
    return _column_exists_mysql_sync(conn, table, column)


# Schema-Aenderungen die idempotent angewendet werden.
# Format: (table, column, ddl_fragment)
_COLUMN_ADDITIONS: list[tuple[str, str, str]] = [
    # 2026-07-25: Backup-Kontingent je Container, pro Org vom Super-Admin gesetzt.
    # Default 20 GB (über dem größten Bestandsbackup von 8,9 GB), 0 = unbegrenzt.
    ("organizations", "max_backup_gb_per_container", "INT NOT NULL DEFAULT 20"),
    # 2026-05-04: USt-Felder fuer Billing-Settings (Sub-Prozess Invoice-Generator)
    ("billing_settings", "vat_percent", "FLOAT NOT NULL DEFAULT 19.0"),
    ("org_billing_settings", "vat_percent", "FLOAT NULL DEFAULT NULL"),
    # 2026-05-08: Template-Builder Phase 1 (ADR 0002).
    # Alle Spalten nullable bzw. mit sicherem Default — Bestand bleibt valide.
    ("org_templates", "category", "VARCHAR(50) NULL"),
    ("org_templates", "icon", "VARCHAR(120) NULL"),
    ("org_templates", "visibility", "VARCHAR(20) NOT NULL DEFAULT 'private'"),
    ("org_templates", "beta", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("org_templates", "image_source", "VARCHAR(20) NOT NULL DEFAULT 'registry'"),
    ("org_templates", "dockerfile", "TEXT NULL"),
    ("org_templates", "build_context_path", "VARCHAR(500) NULL"),
    ("org_templates", "built_image_tag", "VARCHAR(300) NULL"),
    ("org_templates", "ports", "JSON NULL"),
    ("org_templates", "files_root", "VARCHAR(300) NULL"),
    ("org_templates", "command_template", "TEXT NULL"),
    ("org_templates", "run_mode", "VARCHAR(20) NULL"),
    ("org_templates", "tabs", "JSON NULL"),
    ("org_templates", "actions", "JSON NULL"),
    ("org_templates", "player_list_config", "JSON NULL"),
    ("org_templates", "console_config", "JSON NULL"),
    ("org_templates", "mods_config", "JSON NULL"),
    ("org_templates", "version", "INT NOT NULL DEFAULT 1"),
    ("org_templates", "updated_at", "DATETIME NULL"),
    # 2026-07-18: Tickets pro Org mit Eskalation an den Betreiber.
    # ACHTUNG: SQLAlchemy speichert bei Enum-Spalten die Member-NAMEN
    # (z. B. 'SUPER_ADMIN'), nicht die Values ('super_admin').
    ("tickets", "level", "VARCHAR(20) NOT NULL DEFAULT 'ORG'"),
    # 2026-07-18: Billing auf Stundenpreise umgestellt. Alte Tagespreis-
    # Spalten bleiben in der DB stehen (nicht mehr gemappt), Backfill
    # rechnet bestehende Werte /24 um.
    ("billing_settings", "price_per_ram_gb_hour", "FLOAT NOT NULL DEFAULT 0.001"),
    ("billing_settings", "price_per_cpu_core_hour", "FLOAT NOT NULL DEFAULT 0.001"),
    ("billing_settings", "price_per_container_hour", "FLOAT NOT NULL DEFAULT 0.004"),
    ("org_billing_settings", "price_per_ram_gb_hour", "FLOAT NULL DEFAULT NULL"),
    ("org_billing_settings", "price_per_cpu_core_hour", "FLOAT NULL DEFAULT NULL"),
    ("org_billing_settings", "price_per_container_hour", "FLOAT NULL DEFAULT NULL"),
    # 2026-07-25: Template-Bundles. Das Startscript liegt als eigene Datei
    # im Bundle (Tabelle template_files, via create_all angelegt); diese
    # Spalte merkt sich nur den Pfad für einen originalgetreuen Export.
    ("org_templates", "command_file", "VARCHAR(255) NULL"),
    # 2026-07-25: Discord-Anmeldung. Die Tabellen org_discord_guilds und
    # org_discord_role_maps entstehen über create_all; hier nur die beiden
    # Spalten an der bestehenden users-Tabelle. Der UNIQUE-Index auf
    # discord_id steht in _UNIQUE_ADDITIONS (NULL kollidiert in MySQL nicht,
    # Bestandsnutzer ohne Discord bleiben also unbeeinflusst).
    ("users", "discord_id", "VARCHAR(32) NULL"),
    ("users", "discord_username", "VARCHAR(64) NULL"),
    # Herkunft der Mitgliedschaft. Default 0 ist hier die entscheidende
    # Sicherung: aller Bestand gilt als „manuell" und wird vom Discord-Sync
    # nie angefasst.
    ("org_memberships", "discord_managed", "TINYINT(1) NOT NULL DEFAULT 0"),
    # 2026-07-25: Billing-Bereich pro Org ein-/ausschaltbar. Default 1 =
    # Bestandsverhalten, alle vorhandenen Orgs sehen Billing weiterhin.
    ("organizations", "billing_enabled", "TINYINT(1) NOT NULL DEFAULT 1"),
    # 2026-08-03: ntfy-Push je Nutzer. Default 0 — niemand bekommt ungefragt
    # Push, der Kanal entsteht erst durch das Koppeln im Profil.
    ("users", "ntfy_topic", "VARCHAR(64) NULL"),
    ("users", "ntfy_enabled", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("users", "ntfy_events", "VARCHAR(500) NULL"),
    # 2026-08-03: Eigene Panel-Aktionen aufs eigene Handy. Default 0 =
    # Bestandsverhalten (der Auslöser wird ausgenommen).
    ("users", "ntfy_own_actions", "TINYINT(1) NOT NULL DEFAULT 0"),
    # 2026-11-12: Multi-Node. Tabellen regions/nodes/org_regions entstehen über
    # create_all. NULL = lokaler Node; `services/nodes.ensure_local_node` trägt
    # den Bestand beim Start nach. Bewusst ohne FK im ALTER (create_all legt ihn
    # nur bei Neuinstallation an) — der Code behandelt NULL und Fremd-IDs.
    ("servers", "node_id", "INT NULL"),
    ("backups", "node_id", "INT NULL"),
]


# Einmalige Daten-Backfills, die NUR laufen, wenn die zugehörige Spalte
# in diesem Lauf neu angelegt wurde. Format: {(table, column): sql}.
_POST_ADD_BACKFILLS: dict[tuple[str, str], str] = {
    # Bestehende Tickets ohne Org waren faktisch an den Betreiber gerichtet
    # (das Frontend sendete vor 2026-07-18 nie eine org_id).
    ("tickets", "level"): "UPDATE tickets SET level = 'SUPER_ADMIN' WHERE org_id IS NULL",
    # Billing: bestehende Tagespreise auf Stundenpreise umrechnen
    ("billing_settings", "price_per_ram_gb_hour"):
        "UPDATE billing_settings SET price_per_ram_gb_hour = price_per_ram_gb / 24",
    ("billing_settings", "price_per_cpu_core_hour"):
        "UPDATE billing_settings SET price_per_cpu_core_hour = price_per_cpu_core / 24",
    ("billing_settings", "price_per_container_hour"):
        "UPDATE billing_settings SET price_per_container_hour = price_per_container / 24",
    ("org_billing_settings", "price_per_ram_gb_hour"):
        "UPDATE org_billing_settings SET price_per_ram_gb_hour = price_per_ram_gb / 24 "
        "WHERE price_per_ram_gb IS NOT NULL",
    ("org_billing_settings", "price_per_cpu_core_hour"):
        "UPDATE org_billing_settings SET price_per_cpu_core_hour = price_per_cpu_core / 24 "
        "WHERE price_per_cpu_core IS NOT NULL",
    ("org_billing_settings", "price_per_container_hour"):
        "UPDATE org_billing_settings SET price_per_container_hour = price_per_container / 24 "
        "WHERE price_per_container IS NOT NULL",
}


# Spalten, die ihre Nullability ändern müssen.
# Format: (table, column, new_definition).
# Der Helfer prüft die aktuelle Nullability und alteriert nur, wenn nötig.
_COLUMN_NULLABILITY_CHANGES: list[tuple[str, str, str]] = [
    # 2026-05-08: created_by darf NULL sein — System-Templates haben keinen User
    ("org_templates", "created_by", "INT NULL"),
]


# M6: Idempotente UNIQUE-Constraints. Format: (table, index_name, ddl_body).
# `ddl_body` ist der Teil nach `ADD` in `ALTER TABLE ... ADD ...` (ohne
# das führende `ADD`). Der Helfer prüft per information_schema, ob der
# Constraint schon existiert.
_UNIQUE_ADDITIONS: list[tuple[str, str, str]] = [
    # 2026-07-17: Server-Subdomain-Race schließen (Review Punkt Mittel M6).
    #   MySQL zählt NULL-Werte im UNIQUE-Index nicht als Kollision — Server
    #   ohne Domain bleiben also unbeeinflusst.
    ("servers", "uq_servers_domain", "UNIQUE KEY uq_servers_domain (domain)"),
    # 2026-07-25: Ersatz für uq_invite_user_org_status (siehe _INDEX_DROPS).
    #   Funktionaler Index (MySQL 8.0.13+): unique nur solange status='pending';
    #   accepted/declined ergeben NULL-Tupel und kollidieren nie — Historie
    #   mehrerer Einladungen pro User+Org bleibt damit erlaubt.
    (
        "org_invites",
        "uq_invite_pending",
        "UNIQUE KEY uq_invite_pending ("
        "(CASE WHEN status = 'pending' THEN user_id END), "
        "(CASE WHEN status = 'pending' THEN org_id END))",
    ),
    # 2026-07-25: Ein Discord-Account darf nur auf einen Panel-Account zeigen —
    # sonst wäre beim Login mehrdeutig, wessen Mitgliedschaften zu syncen sind.
    ("users", "uq_users_discord_id", "UNIQUE KEY uq_users_discord_id (discord_id)"),
]


# 2026-12-03: Normale Indizes für bestehende Tabellen (create_all legt sie nur bei
# neuen Tabellen an). Format wie _UNIQUE_ADDITIONS; SQLite überspringt sie dort.
_INDEX_ADDITIONS: list[tuple[str, str, str]] = [
    (
        "activity_logs",
        "ix_activity_logs_org_created",
        "INDEX ix_activity_logs_org_created (org_id, created_at)",
    ),
]


# 2026-07-25: Stütz-Indizes, die VOR _INDEX_DROPS angelegt werden müssen.
# MySQL verweigert das Droppen eines Index mit Fehler 1553, wenn er der letzte
# ist, der einen Foreign Key trägt (hier: FK org_invites.user_id, bisher vom
# Composite-Index uq_invite_user_org_status abgedeckt — der funktionale
# Ersatz-Index kann keinen FK tragen). Format: (table, index_name, ddl_body).
_INDEX_ADDITIONS_PRE_DROP: list[tuple[str, str, str]] = [
    ("org_invites", "ix_org_invites_user_id", "INDEX ix_org_invites_user_id (user_id)"),
]


# 2026-07-25: Indizes/Constraints, die entfernt werden müssen (vor _UNIQUE_ADDITIONS
# ausgeführt). Format: (table, index_name).
_INDEX_DROPS: list[tuple[str, str]] = [
    # uq_invite_user_org_status über (user_id, org_id, status) verhinderte, dass
    # ein User für dieselbe Org ein zweites Mal accepted/declined haben kann —
    # accept/decline liefen dann in 1062 Duplicate Entry → 500. Ersetzt durch
    # uq_invite_pending (nur pending eindeutig).
    ("org_invites", "uq_invite_user_org_status"),
]


def _index_exists_sync(conn: Connection, table: str, index_name: str) -> bool:
    """Prüft ob ein Index/Constraint mit dem Namen existiert.

    SQLite unterstützt keine benannten UNIQUE-Constraints wie MySQL, dort
    liefern wir konservativ True zurück — die Migration wird übersprungen.
    Im Test-Modus (SQLite) definieren die SQLAlchemy-Models die Constraint
    ohnehin per `Base.metadata.create_all`.
    """
    if _is_sqlite(conn):
        return True
    result = conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
        ),
        {"t": table, "i": index_name},
    )
    return (result.scalar() or 0) > 0


def _column_is_nullable_sync(conn: Connection, table: str, column: str) -> bool | None:
    """Liefert True/False, wenn die Nullability bekannt ist; sonst None.

    SQLite kennt PRAGMA table_info, MySQL information_schema. Andere
    Backends werden konservativ mit None abgehandelt.
    """
    if _is_sqlite(conn):
        result = conn.execute(text(f"PRAGMA table_info({table})"))
        for row in result.fetchall():
            if row[1] == column:
                # row[3] = notnull (1 = NOT NULL, 0 = NULLable)
                return row[3] == 0
        return None
    # MySQL
    result = conn.execute(
        text(
            "SELECT IS_NULLABLE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    )
    val = result.scalar()
    if val is None:
        return None
    return str(val).upper() == "YES"


async def run_startup_migrations_async(conn: AsyncConnection) -> list[str]:
    """Wendet alle ausstehenden Spalten-Aenderungen an. Gibt Liste der
    durchgefuehrten Aktionen zurueck (fuer Logging)."""
    # Pruefe ob wir in Test-Mode sind
    if os.environ.get("NEXUS_TEST_MODE") == "1":
        # In Tests keine Migrationen durchfuehren
        return []

    applied: list[str] = []
    for table, column, ddl in _COLUMN_ADDITIONS:
        if await _column_exists_async(conn, table, column):
            continue
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        applied.append(f"{table}.{column}")
        backfill = _POST_ADD_BACKFILLS.get((table, column))
        if backfill:
            await conn.execute(text(backfill))
            applied.append(f"{table}.{column}:backfill")
    return applied


def run_startup_migrations(conn: Connection) -> list[str]:
    """Wendet alle ausstehenden Spalten-Aenderungen an. Gibt Liste der
    durchgefuehrten Aktionen zurueck (fuer Logging)."""
    # Pruefe ob wir in Test-Mode sind
    if os.environ.get("NEXUS_TEST_MODE") == "1":
        # In Tests keine Migrationen durchfuehren
        return []

    applied: list[str] = []
    for table, column, ddl in _COLUMN_ADDITIONS:
        if _column_exists_sync(conn, table, column):
            continue
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        applied.append(f"{table}.{column}")
        backfill = _POST_ADD_BACKFILLS.get((table, column))
        if backfill:
            conn.execute(text(backfill))
            applied.append(f"{table}.{column}:backfill")

    # Nullability-Anpassungen (nur falls Spalte aktuell NOT NULL ist).
    # SQLite unterstützt kein ALTER COLUMN — dort wird übersprungen.
    if not _is_sqlite(conn):
        for table, column, new_def in _COLUMN_NULLABILITY_CHANGES:
            if not _column_exists_sync(conn, table, column):
                continue
            is_nullable = _column_is_nullable_sync(conn, table, column)
            if is_nullable is True:
                continue
            conn.execute(text(f"ALTER TABLE {table} MODIFY COLUMN {column} {new_def}"))
            applied.append(f"{table}.{column}=NULL")

    # 2026-07-25: Obsolete Indizes entfernen (muss vor _UNIQUE_ADDITIONS laufen,
    # damit Ersatz-Indizes sauber nachgezogen werden). SQLite wird übersprungen
    # (_index_exists_sync liefert dort konservativ True → Drop würde greifen,
    # daher expliziter Guard).
    if not _is_sqlite(conn):
        for table, index_name, ddl_body in _INDEX_ADDITIONS_PRE_DROP:
            if _index_exists_sync(conn, table, index_name):
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD {ddl_body}"))
            applied.append(f"{table}.{index_name}")
        for table, index_name in _INDEX_DROPS:
            if not _index_exists_sync(conn, table, index_name):
                continue
            conn.execute(text(f"ALTER TABLE {table} DROP INDEX {index_name}"))
            applied.append(f"{table}.{index_name}:dropped")

    # M6: UNIQUE-Constraints (und normale Indizes) idempotent hinzufügen.
    for table, index_name, ddl_body in _UNIQUE_ADDITIONS + _INDEX_ADDITIONS:
        if _index_exists_sync(conn, table, index_name):
            continue
        conn.execute(text(f"ALTER TABLE {table} ADD {ddl_body}"))
        applied.append(f"{table}.{index_name}")
    return applied
