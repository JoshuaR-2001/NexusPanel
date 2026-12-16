"""INI-Writer fuer Template-Framework v2.

Einfache key=value Notation, optional mit Sektions-Header. Werte werden
typgerecht serialisiert (bool -> True/False, str -> "value", None -> leerer
String). Komplexe INI-Formate (z.B. PalWorldSettings.ini mit verschachtelten
OptionSettings-Tupeln) werden nicht von diesem generischen Writer abgedeckt
und bleiben in spezialisierten Modulen wie palworld_settings.py.
"""

from __future__ import annotations

from typing import Any


def _serialize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, (int, float)):
        return str(value)
    return f'"{value}"' if any(c in str(value) for c in (" ", ",", "=")) else str(value)


def render(values: dict[str, Any], section: str | None = None) -> str:
    lines: list[str] = []
    if section:
        header = section if section.startswith("[") else f"[{section}]"
        lines.append(header)
    for key, val in values.items():
        lines.append(f"{key}={_serialize(val)}")
    return "\n".join(lines) + "\n"
