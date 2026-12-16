"""Minecraft server.properties Schema, Parser und Serializer fuer Minecraft Server.

Die Properties-Datei liegt im Container unter:
  /data/server.properties (standard von itzg/minecraft-server)

Aufbau:
  key=value
  key=true/false
  key=123
"""

from typing import Any

PROPERTIES_PATH = "/data/server.properties"

# Schema: (key, type, default, group, label, options_or_none)
# Typen:
#   bool       -> true/false
#   int        -> 123
#   str        -> value
#   enum       -> identifier (from options)
SCHEMA: list[tuple] = [
    # === Spielwelt ===
    ("difficulty", "enum", "normal", "Spielwelt", "Schwierigkeit", ["peaceful", "easy", "normal", "hard"]),
    ("gamemode", "enum", "survival", "Spielwelt", "Spielmodus", ["survival", "creative", "adventure", "spectator"]),
    ("max-players", "int", 20, "Spielwelt", "Max. Spieler", None),
    ("pvp", "bool", True, "Spielwelt", "PvP aktivieren", None),
    ("allow-nether", "bool", True, "Spielwelt", "Nether erlauben", None),
    ("allow-end", "bool", True, "Spielwelt", "End erlauben", None),
    ("generate-structures", "bool", True, "Spielwelt", "Strukturen generieren", None),
    ("spawn-animals", "bool", True, "Spielwelt", "Tiere spawnen", None),
    ("spawn-npcs", "bool", True, "Spielwelt", "NPCs spawnen", None),
    ("spawn-monsters", "bool", True, "Spielwelt", "Monster spawnen", None),
    ("spawn-protection", "int", 16, "Spielwelt", "Spawn-Schutzradius", None),

    # === World Settings ===
    ("level-seed", "str", "", "World Settings", "Level Seed", None),
    ("level-name", "str", "world", "World Settings", "Welt-Name", None),
    ("level-type", "enum", "default", "World Settings", "Welt-Typ", ["default", "flat", "large_biomes", "amplified", "customized"]),
    ("hardcore", "bool", False, "World Settings", "Hardcore-Modus", None),
    ("view-distance", "int", 10, "World Settings", "Sichtweite (Chunks)", None),
    ("simulation-distance", "int", 10, "World Settings", "Simulationsdistanz", None),

    # === Netzwerk ===
    ("server-ip", "str", "", "Netzwerk", "Server-IP (leer fuer alle)", None),
    ("server-port", "int", 25565, "Netzwerk", "Server-Port", None),
    ("player-idle-timeout", "int", 0, "Netzwerk", "Idle-Timeout (Minuten)", None),
    ("max-world-size", "int", 29999999, "Netzwerk", "Max. Weltgroesse", None),

    # === RCON ===
    ("rcon.port", "int", 25575, "RCON", "RCON Port", None),
    ("rcon.password", "str", "", "RCON", "RCON Passwort", None),
    ("rcon.enabled", "bool", False, "RCON", "RCON aktivieren", None),

    # === Chat & Logging ===
    ("enable-command-block", "bool", False, "Chat & Logging", "Command-Blöcke", None),
    ("enable-query", "bool", False, "Chat & Logging", "Query-Protokoll", None),
    ("query.port", "int", 25565, "Chat & Logging", "Query Port", None),
    ("query.enabled", "bool", False, "Chat & Logging", "Query aktivieren", None),
    ("log-commands", "bool", False, "Chat & Logging", "Befehle loggen", None),
    ("send-command-feedback", "bool", True, "Chat & Logging", "Befehls-Feedback", None),
    ("show-coordinates", "bool", True, "Chat & Logging", "Koordinaten anzeigen", None),

    # === Server properties (allgemein) ===
    ("motd", "str", "A Minecraft Server", "Server", "Server-Nachricht (MOTD)", None),
    ("enforce-secure-chat", "bool", True, "Server", "Sichere Chat-Verbindung", None),
    ("resource-pack", "str", "", "Server", "Resource-Pack URL", None),
    ("resource-pack-hash", "str", "", "Server", "Resource-Pack Hash", None),
    ("enforce-whitelist", "bool", False, "Server", "Whitelist erzwingen", None),
    ("white-list", "bool", False, "Server", "Whitelist aktivieren", None),
    ("use-native-transport", "bool", True, "Server", "Native Transport", None),
    ("allow-flight", "bool", False, "Server", "Fliegen erlauben", None),
    ("prevent-proxy-connections", "bool", False, "Server", "Proxy-Verbindungen verhindern", None),
]

# Standard-Werte für Type=neoforge/forge
FORGE_SCHEMA_EXTRA: list[tuple] = [
    ("forge.auto-consume-mods", "bool", True, "Forge", "Automatisch Mods konsumieren", None),
    ("forge.experimental-settings", "bool", False, "Forge", "Experimentelle Einstellungen", None),
]


def schema_for_api() -> list[dict]:
    """Schema in JSON-tauglicher Form fuer Frontend."""
    out: list[dict] = []
    for key, ftype, default, group, label, options in SCHEMA:
        out.append({
            "key": key,
            "type": ftype,
            "default": default,
            "group": group,
            "label": label,
            "options": options,
        })
    return out


def defaults() -> dict[str, Any]:
    """Standard-Werte als Dict."""
    return {item[0]: item[2] for item in SCHEMA}


def _coerce(ftype: str, raw: str) -> Any:
    """String in passenden Typ umwandeln."""
    raw = raw.strip()
    if ftype == "bool":
        return raw.lower() == "true"
    if ftype == "int":
        try:
            return int(raw)
        except ValueError:
            return 0
    if ftype == "str":
        return raw
    if ftype == "enum":
        return raw
    return raw


def _format(ftype: str, value: Any) -> str:
    """Wert fuer Properties-Datei formatieren."""
    if ftype == "bool":
        return "true" if bool(value) else "false"
    if ftype == "int":
        return str(int(value))
    if ftype == "str":
        return str(value) if value is not None else ""
    if ftype == "enum":
        return str(value) if value is not None else ""
    return str(value)


def parse_properties(text: str) -> dict[str, Any]:
    """Komplette server.properties in ein Dict parsen."""
    result = defaults()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        # Versuche passenden Typ zu finden
        for schema_key, ftype, _default, _group, _label, _opts in SCHEMA:
            if schema_key == key:
                result[key] = _coerce(ftype, value)
                break
    return result


def serialize_properties(values: dict[str, Any]) -> str:
    """Werte als server.properties serialisieren."""
    lines: list[str] = []
    for key, ftype, _default, _group, _label, _opts in SCHEMA:
        v = values.get(key, _default)
        lines.append(f"{key}={_format(ftype, v)}")
    return "\n".join(lines) + "\n"
