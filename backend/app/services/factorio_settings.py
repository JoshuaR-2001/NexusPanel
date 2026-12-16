"""Schema und Serialisierung fuer Factorios server-settings.json.

Das Image `factoriotools/factorio` kopiert beim ersten Start lediglich
`server-settings.example.json` nach `$CONFIG/server-settings.json` und fasst
die Datei danach nie wieder an — es gibt **kein** ENV-Templating fuer
Servername, Passwort & Co. Diese Werte muss daher das Panel direkt in die
Datei schreiben (analog Palworld/Minecraft).

Wichtig: Die Originaldatei enthaelt zahlreiche `_comment_*`-Felder und
Optionen, die das Panel bewusst nicht anbietet. Beim Speichern wird deshalb
das vorhandene JSON geladen und **nur** um die bekannten Keys ergaenzt —
niemals aus Defaults neu aufgebaut.
"""

import json
from typing import Any

SETTINGS_PATH = "/factorio/config/server-settings.json"

# (key, type, default, group, label, options, secret)
# `key` ist der Pfad im JSON; Punkte adressieren verschachtelte Objekte
# (z. B. "visibility.public").
SCHEMA: list[tuple[str, str, Any, str, str, list[str] | None, bool]] = [
    # === Allgemein ===
    ("name", "str", "Factorio Server", "Allgemein", "Servername", None, False),
    ("description", "str", "", "Allgemein", "Beschreibung", None, False),
    ("max_players", "int", 0, "Allgemein", "Max. Spieler (0 = unbegrenzt)", None, False),

    # === Zugang ===
    ("game_password", "str", "", "Zugang", "Server-Passwort (leer = keins)", None, True),
    (
        "require_user_verification", "bool", True, "Zugang",
        "Factorio-Account-Verifizierung verlangen", None, False,
    ),
    (
        "afk_autokick_interval", "int", 0, "Zugang",
        "AFK-Kick nach Minuten (0 = aus)", None, False,
    ),

    # === Sichtbarkeit ===
    (
        "visibility.public", "bool", False, "Sichtbarkeit",
        "Im oeffentlichen Serverbrowser listen", None, False,
    ),
    ("visibility.lan", "bool", True, "Sichtbarkeit", "Im LAN sichtbar", None, False),
    (
        "username", "str", "", "Sichtbarkeit",
        "Factorio.com-Benutzername (fuer Serverbrowser)", None, False,
    ),
    (
        "token", "str", "", "Sichtbarkeit",
        "Factorio.com-Token (fuer Serverbrowser)", None, True,
    ),

    # === Spiel ===
    ("autosave_interval", "int", 10, "Spiel", "Autosave-Intervall (Minuten)", None, False),
    ("autosave_slots", "int", 5, "Spiel", "Autosave-Slots", None, False),
    ("allow_commands", "enum", "admins-only", "Spiel", "Befehle erlauben",
     ["true", "false", "admins-only"], False),
    (
        "only_admins_can_pause_the_game", "bool", True, "Spiel",
        "Nur Admins duerfen pausieren", None, False,
    ),
]


def secret_keys() -> set[str]:
    """Feldschlüssel, deren Werte nur mit `server.edit` im Klartext ausgeliefert
    werden (Server-Passwort, Factorio.com-Token). Sonst könnten Viewer/Guest sie
    über den Settings-Endpunkt auslesen.
    """
    return {row[0] for row in SCHEMA if len(row) > 6 and row[6]}


def schema_for_api() -> list[dict]:
    """Schema in JSON-tauglicher Form fuer das Frontend."""
    return [
        {
            "key": key,
            "type": ftype,
            "default": default,
            "group": group,
            "label": label,
            "options": options,
            "secret": secret,
        }
        for key, ftype, default, group, label, options, secret in SCHEMA
    ]


def defaults() -> dict[str, Any]:
    """Default-Werte aller bekannten Keys (flach, mit Punkt-Pfaden)."""
    return {item[0]: item[2] for item in SCHEMA}


def _get_path(data: dict, path: str) -> Any:
    """Verschachtelten Wert per Punkt-Pfad lesen; None wenn nicht vorhanden."""
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _set_path(data: dict, path: str, value: Any) -> None:
    """Verschachtelten Wert per Punkt-Pfad setzen (Zwischenebenen anlegen)."""
    parts = path.split(".")
    current = data
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            current[part] = nxt
        current = nxt
    current[parts[-1]] = value


def _coerce(value: Any, ftype: str, fallback: Any) -> Any:
    """Wert in den Schema-Typ ueberfuehren; bei Unsinn den Fallback nehmen."""
    try:
        if ftype == "bool":
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("true", "1", "yes", "on")
        if ftype == "int":
            if isinstance(value, bool):
                return fallback
            return int(value)
        if ftype == "enum":
            return str(value)
        return "" if value is None else str(value)
    except (TypeError, ValueError):
        return fallback


def parse_settings(text: str) -> dict[str, Any]:
    """server-settings.json in ein flaches {key: wert}-Dict ueberfuehren.

    Unbekannte bzw. fehlende Keys werden mit den Schema-Defaults aufgefuellt,
    damit das Frontend immer ein vollstaendiges Formular rendern kann.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return defaults()
    if not isinstance(data, dict):
        return defaults()

    out: dict[str, Any] = {}
    for key, ftype, default, _group, _label, _options, _secret in SCHEMA:
        raw = _get_path(data, key)
        out[key] = default if raw is None else _coerce(raw, ftype, default)
    return out


def merge_settings(original: str | None, values: dict[str, Any]) -> str:
    """Werte in die bestehende server-settings.json einpflegen.

    Nur bekannte Schema-Keys werden geschrieben. Alle uebrigen Felder der
    Originaldatei (u. a. die `_comment_*`-Hinweise und Optionen, die das Panel
    nicht anbietet) bleiben unveraendert erhalten.
    """
    base: dict[str, Any] = {}
    if original:
        try:
            loaded = json.loads(original)
            if isinstance(loaded, dict):
                base = loaded
        except json.JSONDecodeError:
            base = {}

    known = {item[0]: item for item in SCHEMA}
    for key, value in (values or {}).items():
        spec = known.get(key)
        if spec is None:
            continue  # unbekannte Keys ignorieren statt durchreichen
        _set_path(base, key, _coerce(value, spec[1], spec[2]))

    return json.dumps(base, indent=2, ensure_ascii=False) + "\n"
