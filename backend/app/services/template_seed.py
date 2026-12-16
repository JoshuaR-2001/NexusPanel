"""Seed-Service: System-Templates aus YAML in die DB importieren.

Wird beim Backend-Start im Lifespan-Hook aufgerufen (siehe ``main.py``).
Idempotent: existiert ein Template mit gleichem Slug bereits als
System-Template (``org_id IS NULL`` und ``visibility='system'``), wird
es aktualisiert; sonst wird es neu angelegt.

Hintergrund: Phase 1 des Template-Builders (ADR 0002) macht die DB zur
Source-of-Truth für alle Templates. Die YAML-Dateien bleiben als
Seed-Quelle erhalten, damit eine frische Installation oder ein
DB-Reset wieder den bekannten Stand bekommt.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org_template import OrgTemplate
from app.models.template_file import TemplateFile
from app.services.templates import get_bundle_files, load_all_templates

logger = logging.getLogger(__name__)


async def _sync_bundle_files(
    db: AsyncSession, template_id: int, files: dict[str, str]
) -> None:
    """Bundle-Dateien eines System-Templates in ``template_files`` spiegeln.

    Disk ist hier die Quelle: Dateien, die im Bundle-Ordner nicht mehr
    existieren, werden auch in der DB entfernt. Für Org-Templates gilt
    das Gegenteil — dort ist die DB die einzige Quelle.
    """
    existing = {
        row.path: row
        for row in (
            await db.execute(
                select(TemplateFile).where(TemplateFile.template_id == template_id)
            )
        ).scalars()
    }

    for path, content in files.items():
        row = existing.pop(path, None)
        if row is None:
            db.add(TemplateFile(template_id=template_id, path=path, content=content))
        elif row.content != content:
            row.content = content
            row.updated_at = datetime.utcnow()

    for row in existing.values():
        await db.delete(row)


# Sonderfall: Tab-Listen pro System-Template-Slug. Built-in-Tabs sind
# heute schon implementierte Komponenten in `pages/ServerDetail/tabs/`,
# die nur über `type` referenziert werden.
_SLUG_TABS: dict[str, list[dict[str, Any]]] = {
    "python_runner": [
        {"key": "overview", "label": "Übersicht", "type": "builtin:overview"},
        {"key": "stats", "label": "Monitoring", "type": "builtin:stats"},
        {"key": "console", "label": "Console", "type": "builtin:console"},
        {"key": "logs", "label": "Logs", "type": "builtin:logs"},
        {"key": "files", "label": "Dateien", "type": "builtin:files"},
        {"key": "backups", "label": "Backups", "type": "builtin:backups"},
        {"key": "code", "label": "Code", "type": "builtin:code"},
        {"key": "env", "label": "Env", "type": "builtin:env"},
        {"key": "runner_config", "label": "Config", "type": "builtin:runner-config"},
    ],
}


def _default_tabs(yaml_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Tab-Liste aus YAML-Daten ableiten (für nicht-Sonderfall-Templates)."""
    tabs: list[dict[str, Any]] = [
        {"key": "overview", "label": "Übersicht", "type": "builtin:overview"},
        {"key": "stats", "label": "Monitoring", "type": "builtin:stats"},
    ]

    console_cfg = yaml_data.get("console") or {}
    if console_cfg.get("attach", True):
        tabs.append({"key": "console", "label": "Console", "type": "builtin:console"})

    tabs.append({"key": "logs", "label": "Logs", "type": "builtin:logs"})

    if yaml_data.get("player_list"):
        tabs.append(
            {
                "key": "players",
                "label": "Spieler",
                "type": "builtin:players",
                "config": yaml_data.get("player_list") or {},
            }
        )

    tabs.append({"key": "files", "label": "Dateien", "type": "builtin:files"})
    tabs.append({"key": "backups", "label": "Backups", "type": "builtin:backups"})
    tabs.append({"key": "config", "label": "Konfiguration", "type": "builtin:config"})
    return tabs


def _build_seed_payload(yaml_data: dict[str, Any]) -> dict[str, Any]:
    """Mappt eine YAML-Definition auf das OrgTemplate-Schema."""
    slug = yaml_data["slug"]
    tabs = _SLUG_TABS.get(slug) or _default_tabs(yaml_data)

    # Space Engineers: eigener Mods-Tab (Einzelmods + Steam-Kollektionen,
    # api/space_engineers.py) — nach dem Konfigurations-Tab einsortiert.
    # Per Präfix: auch die Ausweich-Variante space_engineers_wine.
    if slug.startswith("space_engineers") and not any(t.get("type") == "builtin:se-mods" for t in tabs):
        tabs = tabs + [{"key": "se_mods", "label": "Mods", "type": "builtin:se-mods"}]

    # Minecraft Java: Mod-/Plugin-Browser und Modpack-Wahl (api/minecraft.py).
    # Beide Tabs haengen am Slug, nicht am Servertyp — ob Mods, Plugins oder
    # gar nichts geht, entscheidet zur Laufzeit services/mods.resolve_target()
    # anhand von TYPE. Ein Vanilla-Server bekommt den Tab also zu sehen und
    # darin die Erklaerung, warum er leer bleibt.
    if slug == "minecraft_java":
        if not any(t.get("type") == "builtin:mc-mods" for t in tabs):
            tabs = tabs + [{"key": "mc_mods", "label": "Mods", "type": "builtin:mc-mods"}]
        if not any(t.get("type") == "builtin:mc-modpacks" for t in tabs):
            tabs = tabs + [{"key": "mc_modpacks", "label": "Modpacks",
                            "type": "builtin:mc-modpacks"}]

    files_cfg = yaml_data.get("files") or {}
    mods_cfg = yaml_data.get("mods") or {}

    return {
        "slug": slug,
        "name": yaml_data["name"],
        "description": yaml_data.get("description", ""),
        "category": yaml_data.get("category"),
        "icon": None,
        "visibility": "system",
        "beta": bool(yaml_data.get("beta", False)),
        "image": yaml_data["image"],
        "image_source": "registry",
        "dockerfile": None,
        "build_context_path": None,
        "built_image_tag": None,
        "routing": yaml_data.get("routing", "tcp"),
        "default_port": yaml_data.get("default_port"),
        "ports": yaml_data.get("ports") or [],
        "environment": yaml_data.get("environment") or {},
        "config_fields": yaml_data.get("config_fields") or [],
        "volumes": yaml_data.get("volumes") or [],
        "files_root": files_cfg.get("root"),
        # command_template ist beim Bundle-Laden bereits aufgelöst
        # (services/templates.load_all_templates → resolve_command);
        # command_file bleibt nur als Herkunftsangabe für den Export.
        "command_template": yaml_data.get("command_template"),
        "command_file": yaml_data.get("command_file"),
        "run_mode": None,
        "tabs": tabs,
        "actions": [],
        "rcon": yaml_data.get("rcon") or {},
        "player_list_config": yaml_data.get("player_list") or {},
        "console_config": yaml_data.get("console") or {},
        "mods_enabled": bool(mods_cfg.get("enabled", False)),
        "mods_config": mods_cfg,
    }


async def seed_system_templates(db: AsyncSession) -> dict[str, int]:
    """Liest alle YAMLs und schreibt sie als System-Templates in die DB.

    Returns:
        ``{"created": N, "updated": M, "skipped": K}`` zur Diagnose.
    """
    yaml_templates = load_all_templates()
    if not yaml_templates:
        logger.info("[template_seed] keine YAML-Templates gefunden, übersprungen")
        return {"created": 0, "updated": 0, "skipped": 0}

    created = 0
    updated = 0
    skipped = 0

    for slug, yaml_data in yaml_templates.items():
        if yaml_data.get("disabled"):
            skipped += 1
            continue

        try:
            payload = _build_seed_payload(yaml_data)
        except KeyError as exc:
            logger.warning(
                "[template_seed] %s: Pflichtfeld %s fehlt — übersprungen",
                slug,
                exc,
            )
            skipped += 1
            continue

        existing = (
            await db.execute(
                select(OrgTemplate).where(
                    OrgTemplate.slug == slug,
                    OrgTemplate.org_id.is_(None),
                )
            )
        ).scalar_one_or_none()

        if existing is None:
            row = OrgTemplate(**payload)
            db.add(row)
            # ID wird für die Datei-Zuordnung gebraucht.
            await db.flush()
            await _sync_bundle_files(db, row.id, get_bundle_files(slug))
            created += 1
        else:
            # Nur System-Templates dürfen vom Seed überschrieben werden.
            # Falls jemand das Template manuell auf 'private' geflippt hat
            # (z. B. zum Editieren), lassen wir es in Ruhe.
            if existing.visibility != "system":
                skipped += 1
                continue
            for key, value in payload.items():
                setattr(existing, key, value)
            existing.version = (existing.version or 1) + 1
            existing.updated_at = datetime.utcnow()
            await _sync_bundle_files(db, existing.id, get_bundle_files(slug))
            updated += 1

    await db.commit()
    logger.info(
        "[template_seed] System-Templates: %s neu, %s aktualisiert, %s übersprungen",
        created,
        updated,
        skipped,
    )
    return {"created": created, "updated": updated, "skipped": skipped}
