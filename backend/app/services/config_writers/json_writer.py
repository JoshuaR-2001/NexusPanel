"""JSON-Writer fuer Template-Framework v2.

Erzeugt eine flache JSON-Datei aus einem Werte-Dict. Geschachtelte Strukturen
sind moeglich, wenn der Wert selbst ein dict/list ist.
"""

from __future__ import annotations

import json
from typing import Any


def render(values: dict[str, Any]) -> str:
    return json.dumps(values, indent=2, ensure_ascii=False) + "\n"
