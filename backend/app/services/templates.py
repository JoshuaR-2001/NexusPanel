"""Template-Loader: YAML-Dateien und Bundle-Ordner laden.

Zwei Ablageformen im Verzeichnis ``app/templates/``:

* **Einzel-YAML** — ``minecraft_java.yaml``. Die klassische Form, für
  Templates die ohne Zusatzdateien auskommen.
* **Bundle-Ordner** — ``space_engineers/`` mit ``template.yaml`` plus
  ``scripts/``, ``files/``, ``docs/``. Für alles, was sonst als
  150-Zeilen-Heredoc in der YAML landen würde.

``command_file`` und ``{{file:…}}``-Platzhalter werden hier beim Laden
zu ``command_template`` aufgelöst. Alle Konsumenten unterhalb sehen
damit exakt dasselbe Shape wie vor der Bundle-Umstellung.

Zusätzlich: ``get_effective_template`` löst ein Template DB-first auf
(Org-Template → System-Template → YAML-Fallback), damit Builder-Templates
zur Laufzeit (RCON-Console, Spielerliste) genauso funktionieren wie die
mitgelieferten Templates.
"""

import logging
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.template_bundle import (
    ALLOWED_PREFIXES,
    ALLOWED_SUFFIXES,
    MANIFEST_NAME,
    BundleError,
    normalize_path,
    resolve_command,
)

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"

_cache: dict[str, dict[str, Any]] = {}
# slug → {bundle-pfad: inhalt}. Einzel-YAMLs haben ein leeres Dict.
_bundle_cache: dict[str, dict[str, str]] = {}


def _load_bundle_dir(directory: Path) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Lädt einen Bundle-Ordner zu ``(config, dateien)``.

    Ordner ohne ``template.yaml`` werden ignoriert (z. B. ``__pycache__``
    oder versehentlich abgelegte Verzeichnisse).
    """
    manifest = directory / MANIFEST_NAME
    if not manifest.is_file():
        return None

    with open(manifest, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not data or "slug" not in data:
        logger.warning("[templates] %s: kein 'slug' im Manifest — übersprungen", manifest)
        return None

    files: dict[str, str] = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(directory).as_posix()
        if rel == MANIFEST_NAME:
            continue
        # Backups (.bak.*) und alles außerhalb der Bundle-Ordner ignorieren —
        # das Verzeichnis wird auch von Hand gepflegt.
        if not rel.startswith(ALLOWED_PREFIXES):
            continue
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            continue
        files[normalize_path(rel)] = path.read_text(encoding="utf-8")

    return data, files


def load_all_templates() -> dict[str, dict[str, Any]]:
    """Alle Templates laden — Einzel-YAMLs und Bundle-Ordner."""
    global _cache
    if _cache:
        return _cache

    candidates: list[tuple[dict[str, Any], dict[str, str], str]] = []

    for yaml_file in sorted(TEMPLATES_DIR.glob("*.yaml")):
        with open(yaml_file, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if data and "slug" in data:
            candidates.append((data, {}, yaml_file.name))

    for directory in sorted(TEMPLATES_DIR.iterdir()):
        if not directory.is_dir() or directory.name.startswith((".", "__")):
            continue
        loaded = _load_bundle_dir(directory)
        if loaded is not None:
            candidates.append((loaded[0], loaded[1], f"{directory.name}/"))

    for data, files, source in candidates:
        slug = data["slug"]
        try:
            resolve_command(data, files)
        except BundleError as exc:
            # Ein kaputtes Bundle darf nicht den Start aller Templates
            # verhindern — es wird übersprungen und laut geloggt.
            logger.error("[templates] %s (%s): %s — übersprungen", slug, source, exc)
            continue
        _cache[slug] = data
        _bundle_cache[slug] = files

    return _cache


def get_bundle_files(slug: str) -> dict[str, str]:
    """Bundle-Dateien eines mitgelieferten Templates (leer bei Einzel-YAML)."""
    load_all_templates()
    return dict(_bundle_cache.get(slug) or {})


def reload_templates() -> int:
    """Cache leeren und Templates neu laden. Gibt Anzahl geladener Templates zurueck."""
    global _cache, _bundle_cache
    _cache = {}
    _bundle_cache = {}
    load_all_templates()
    return len(_cache)


def get_template(slug: str) -> dict[str, Any] | None:
    """Ein einzelnes Template nach Slug laden.

    Liefert auch deaktivierte Templates zurueck, damit bestehende Server,
    deren Template inzwischen disabled wurde, weiterhin funktionieren.
    Die Auswahl-Liste (list_templates) blendet disabled-Templates aus.
    """
    templates = load_all_templates()
    return templates.get(slug)


async def get_effective_template(
    db: AsyncSession, slug: str | None, org_id: int | None
) -> dict[str, Any] | None:
    """Template DB-first auflösen: Org → System → YAML.

    Liefert einen YAML-kompatiblen Dict-Shape, sodass bestehende
    Konsumenten (``rcon``, ``environment``, ``player_list``, ``files``)
    ohne Anpassung funktionieren.
    """
    if not slug:
        return None

    # Lokaler Import — vermeidet zirkulären Import models ↔ services.
    from app.models.org_template import OrgTemplate

    row = None
    if org_id is not None:
        row = (
            await db.execute(
                select(OrgTemplate).where(
                    OrgTemplate.org_id == org_id, OrgTemplate.slug == slug
                )
            )
        ).scalar_one_or_none()
    if row is None:
        row = (
            await db.execute(
                select(OrgTemplate).where(
                    OrgTemplate.org_id.is_(None), OrgTemplate.slug == slug
                )
            )
        ).scalar_one_or_none()
    if row is not None:
        return {
            "slug": row.slug,
            "name": row.name,
            "image": row.image,
            "routing": row.routing or "tcp",
            "default_port": row.default_port,
            "ports": row.ports or [],
            "volumes": row.volumes or [],
            "environment": row.environment or {},
            "rcon": row.rcon or {},
            "config_fields": row.config_fields or [],
            # Builder und Import kennen player_list nicht als eigenes Feld — dort
            # steht das Muster nur in der Konfiguration des Spieler-Tabs. Ohne den
            # Rückgriff galt das Minecraft-Standardmuster, die Liste blieb leer.
            "player_list": row.player_list_config or next(
                (t.get("config") or {} for t in (row.tabs or []) if t.get("type") == "builtin:players"), {}
            ),
            "console": row.console_config or {},
            "files": {"root": row.files_root} if row.files_root else {},
            "command_template": row.command_template,
        }

    return get_template(slug)


def list_templates() -> list[dict[str, Any]]:
    """Alle aktiven Templates als Liste zurueckgeben (ohne deaktivierte und ohne interne Details)."""
    templates = load_all_templates()
    result = []
    for t in templates.values():
        # Deaktivierte Templates aus der Auswahl ausblenden
        if t.get("disabled", False):
            continue
        result.append({
            "slug": t["slug"],
            "name": t["name"],
            "description": t.get("description", ""),
            "image": t["image"],
            "category": t.get("category"),
            "beta": t.get("beta", False),
            "default_port": t.get("default_port"),
            "routing": t.get("routing", "tcp"),
            "config_fields": t.get("config_fields", []),
            "mods_enabled": t.get("mods", {}).get("enabled", False),
        })
    return result
