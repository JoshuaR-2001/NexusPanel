"""Java-properties-Writer fuer Template-Framework v2.

Format: key=value, ein Eintrag pro Zeile, Sonderzeichen escaped.
Wird z.B. von Minecraft (server.properties) verwendet.
"""

from __future__ import annotations

from typing import Any


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _serialize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return _escape(str(value))


def render(values: dict[str, Any]) -> str:
    return "".join(f"{key}={_serialize(val)}\n" for key, val in values.items())
