"""Config-File-Writer fuer Template-Framework v2 (ADR §4.3).

Pure Funktionen die aus einem Dict {key: value} den Inhalt einer Config-Datei
im Zielformat erzeugen. Das tatsaechliche Schreiben in den Container wird
vom Caller (template_renderer / containers-API) uebernommen.

Phase-1-Formate: ini, properties, json
"""

from __future__ import annotations

from typing import Any

from app.services.config_writers import ini as _ini
from app.services.config_writers import json_writer as _json
from app.services.config_writers import properties as _props


def render_config_file(
    fmt: str,
    values: dict[str, Any],
    section: str | None = None,
) -> str:
    """Erzeugt den Datei-Inhalt fuer ein Config-File.

    Args:
        fmt: 'ini' | 'properties' | 'json'
        values: {schluessel: wert}
        section: nur fuer ini, optional Sektions-Header

    Raises:
        ValueError: wenn fmt nicht unterstuetzt
    """
    fmt = (fmt or "").lower()
    if fmt == "ini":
        return _ini.render(values, section=section)
    if fmt == "properties":
        return _props.render(values)
    if fmt == "json":
        return _json.render(values)
    raise ValueError(f"Unbekanntes Config-Format: {fmt}")


SUPPORTED_FORMATS = ("ini", "properties", "json")
