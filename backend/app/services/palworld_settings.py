"""Palworld OptionSettings Schema, Parser und Serializer fuer PalWorldSettings.ini.

Die INI-Datei liegt im Container unter:
  /palworld/Pal/Saved/Config/LinuxServer/PalWorldSettings.ini

Aufbau:
  [/Script/Pal.PalGameWorldSettings]
  OptionSettings=(Difficulty=None,DayTimeSpeedRate=1.000000,...)
"""

from typing import Any

INI_HEADER = "[/Script/Pal.PalGameWorldSettings]"
INI_PATH = "/palworld/Pal/Saved/Config/LinuxServer/PalWorldSettings.ini"

# Schema: (key, type, default, group, label, options_or_none)
# Typen:
#   bool       -> True/False
#   int        -> 123
#   float      -> 1.000000
#   str        -> "value" (in INI mit Quotes)
#   enum       -> identifier (in INI ohne Quotes)
#   multienum  -> (a,b,c) Tupel
SCHEMA: list[tuple] = [
    # === Schwierigkeit & Welt ===
    ("Difficulty", "enum", "None", "Schwierigkeit", "Schwierigkeit", ["None", "Casual", "Normal", "Hard"]),
    ("RandomizerType", "enum", "None", "Schwierigkeit", "Randomizer Typ", ["None", "Region", "All"]),
    ("RandomizerSeed", "str", "", "Schwierigkeit", "Randomizer Seed", None),
    ("bIsRandomizerPalLevelRandom", "bool", False, "Schwierigkeit", "Pal-Level zufaellig", None),
    ("DayTimeSpeedRate", "float", 1.0, "Schwierigkeit", "Tagzeit Geschwindigkeit", None),
    ("NightTimeSpeedRate", "float", 1.0, "Schwierigkeit", "Nachtzeit Geschwindigkeit", None),
    ("ExpRate", "float", 1.0, "Schwierigkeit", "Erfahrungs-Multiplikator", None),

    # === Pals ===
    ("PalCaptureRate", "float", 1.0, "Pals", "Pal Fangrate", None),
    ("PalSpawnNumRate", "float", 1.0, "Pals", "Pal Spawn-Rate", None),
    ("PalDamageRateAttack", "float", 1.0, "Pals", "Pal Schaden (Angriff)", None),
    ("PalDamageRateDefense", "float", 1.0, "Pals", "Pal Schaden (Verteidigung)", None),
    ("PalStomachDecreaceRate", "float", 1.0, "Pals", "Pal Hunger-Rate", None),
    ("PalStaminaDecreaceRate", "float", 1.0, "Pals", "Pal Ausdauer-Rate", None),
    ("PalAutoHPRegeneRate", "float", 1.0, "Pals", "Pal HP-Regeneration", None),
    ("PalAutoHpRegeneRateInSleep", "float", 1.0, "Pals", "Pal HP-Regen im Schlaf", None),
    ("PalEggDefaultHatchingTime", "float", 72.0, "Pals", "Ei-Bruetzeit (Stunden)", None),

    # === Spieler ===
    ("PlayerDamageRateAttack", "float", 1.0, "Spieler", "Spieler Schaden (Angriff)", None),
    ("PlayerDamageRateDefense", "float", 1.0, "Spieler", "Spieler Schaden (Verteidigung)", None),
    ("PlayerStomachDecreaceRate", "float", 1.0, "Spieler", "Spieler Hunger-Rate", None),
    ("PlayerStaminaDecreaceRate", "float", 1.0, "Spieler", "Spieler Ausdauer-Rate", None),
    ("PlayerAutoHPRegeneRate", "float", 1.0, "Spieler", "Spieler HP-Regeneration", None),
    ("PlayerAutoHpRegeneRateInSleep", "float", 1.0, "Spieler", "Spieler HP-Regen im Schlaf", None),
    ("ItemWeightRate", "float", 1.0, "Spieler", "Item-Gewichts-Multiplikator", None),
    ("bEnableNonLoginPenalty", "bool", True, "Spieler", "Strafe bei Nicht-Login", None),
    ("bEnableFastTravel", "bool", True, "Spieler", "Schnellreise erlauben", None),
    ("bEnableFastTravelOnlyBaseCamp", "bool", False, "Spieler", "Schnellreise nur zu Basis", None),
    ("bIsStartLocationSelectByMap", "bool", True, "Spieler", "Startposition per Karte waehlbar", None),
    ("bExistPlayerAfterLogout", "bool", False, "Spieler", "Spieler bleibt nach Logout in Welt", None),

    # === Bauen ===
    ("BuildObjectHpRate", "float", 1.0, "Bauen", "Gebaeude HP", None),
    ("BuildObjectDamageRate", "float", 1.0, "Bauen", "Gebaeude Schaden", None),
    ("BuildObjectDeteriorationDamageRate", "float", 1.0, "Bauen", "Gebaeude Verfall", None),
    ("bBuildAreaLimit", "bool", False, "Bauen", "Bau-Bereich-Limit", None),
    ("MaxBuildingLimitNum", "int", 0, "Bauen", "Max. Gebaeude (0 = unbegrenzt)", None),

    # === Sammeln & Drops ===
    ("CollectionDropRate", "float", 1.0, "Sammeln & Drops", "Sammelobjekt Drop-Rate", None),
    ("CollectionObjectHpRate", "float", 1.0, "Sammeln & Drops", "Sammelobjekt HP", None),
    ("CollectionObjectRespawnSpeedRate", "float", 1.0, "Sammeln & Drops", "Sammelobjekt Respawn", None),
    ("EnemyDropItemRate", "float", 1.0, "Sammeln & Drops", "Gegner Drop-Rate", None),
    ("DropItemMaxNum", "int", 3000, "Sammeln & Drops", "Max. Drops in Welt", None),
    ("DropItemMaxNum_UNKO", "int", 100, "Sammeln & Drops", "Max. UNKO Drops", None),
    ("DropItemAliveMaxHours", "float", 1.0, "Sammeln & Drops", "Drops verschwinden nach (h)", None),

    # === Tod & Strafen ===
    ("DeathPenalty", "enum", "All", "Tod & Strafen", "Tod-Strafe", ["None", "Item", "ItemAndEquipment", "All"]),
    ("bPalLost", "bool", False, "Tod & Strafen", "Pals bei Tod verloren", None),
    ("bHardcore", "bool", False, "Tod & Strafen", "Hardcore-Modus", None),
    ("bCharacterRecreateInHardcore", "bool", False, "Tod & Strafen", "Charakter neu im Hardcore", None),
    ("BlockRespawnTime", "float", 5.0, "Tod & Strafen", "Respawn-Sperre (Sekunden)", None),
    ("RespawnPenaltyDurationThreshold", "float", 0.0, "Tod & Strafen", "Respawn-Strafe Schwelle", None),
    ("RespawnPenaltyTimeScale", "float", 2.0, "Tod & Strafen", "Respawn-Strafe Zeitfaktor", None),

    # === PvP ===
    ("bIsPvP", "bool", False, "PvP", "PvP aktivieren", None),
    ("bEnablePlayerToPlayerDamage", "bool", False, "PvP", "Spieler-zu-Spieler Schaden", None),
    ("bEnableFriendlyFire", "bool", False, "PvP", "Friendly Fire", None),
    ("bCanPickupOtherGuildDeathPenaltyDrop", "bool", False, "PvP", "Drops fremder Gilden aufheben", None),
    ("bEnableDefenseOtherGuildPlayer", "bool", False, "PvP", "Andere Gilden verteidigen", None),
    ("bDisplayPvPItemNumOnWorldMap_BaseCamp", "bool", False, "PvP", "PvP-Items auf Karte (Basis)", None),
    ("bDisplayPvPItemNumOnWorldMap_Player", "bool", False, "PvP", "PvP-Items auf Karte (Spieler)", None),
    ("AdditionalDropItemWhenPlayerKillingInPvPMode", "str", "PlayerDropItem", "PvP", "Zusatz-Drop bei PvP-Kill", None),
    ("AdditionalDropItemNumWhenPlayerKillingInPvPMode", "int", 1, "PvP", "Anzahl Zusatz-Drops", None),
    ("bAdditionalDropItemWhenPlayerKillingInPvPMode", "bool", False, "PvP", "Zusatz-Drops aktivieren", None),

    # === Gilden & Basen ===
    ("BaseCampMaxNum", "int", 128, "Gilden & Basen", "Max. Basen pro Server", None),
    ("BaseCampWorkerMaxNum", "int", 15, "Gilden & Basen", "Max. Arbeiter pro Basis", None),
    ("BaseCampMaxNumInGuild", "int", 4, "Gilden & Basen", "Max. Basen pro Gilde", None),
    ("GuildPlayerMaxNum", "int", 20, "Gilden & Basen", "Max. Spieler pro Gilde", None),
    ("bAutoResetGuildNoOnlinePlayers", "bool", False, "Gilden & Basen", "Gilde leeren bei Inaktivitaet", None),
    ("AutoResetGuildTimeNoOnlinePlayers", "float", 72.0, "Gilden & Basen", "Inaktivitaetsdauer (h)", None),
    ("GuildRejoinCooldownMinutes", "int", 0, "Gilden & Basen", "Wiederbeitritts-Cooldown (min)", None),
    ("bInvisibleOtherGuildBaseCampAreaFX", "bool", False, "Gilden & Basen", "Fremde Basis-FX unsichtbar", None),

    # === Welt & Server ===
    ("WorkSpeedRate", "float", 1.0, "Welt & Server", "Arbeits-Geschwindigkeit", None),
    ("AutoSaveSpan", "float", 30.0, "Welt & Server", "Auto-Save Intervall (s)", None),
    ("bIsMultiplay", "bool", False, "Welt & Server", "Multiplayer", None),
    ("CoopPlayerMaxNum", "int", 4, "Welt & Server", "Max. Coop-Spieler", None),
    ("ServerName", "str", "Default Palworld Server", "Welt & Server", "Server-Name", None),
    # Fehlten im Schema: serialize_ini schreibt nur Schema-Schlüssel, ein gesetztes
    # Beitrittspasswort fiel deshalb bei jedem Neuschreiben der INI heraus.
    ("ServerPlayerMaxNum", "int", 32, "Welt & Server", "Max. Spieler", None),
    ("ServerPassword", "str", "", "Welt & Server", "Beitrittspasswort (leer = offen)", None),
    ("ServerDescription", "str", "", "Welt & Server", "Server-Beschreibung", None),
    ("PublicPort", "int", 8211, "Welt & Server", "Public Port", None),
    ("PublicIP", "str", "", "Welt & Server", "Public IP", None),
    ("Region", "str", "", "Welt & Server", "Region", None),
    ("bUseAuth", "bool", True, "Welt & Server", "Authentifizierung", None),
    ("BanListURL", "str", "https://b.palworldgame.com/api/banlist.txt", "Welt & Server", "Ban-Liste URL", None),
    ("bAllowClientMod", "bool", True, "Welt & Server", "Client-Mods erlauben", None),
    ("bIsUseBackupSaveData", "bool", True, "Welt & Server", "Backup-Saves verwenden", None),
    ("LogFormatType", "enum", "Text", "Welt & Server", "Log-Format", ["Text", "Json"]),
    ("bIsShowJoinLeftMessage", "bool", True, "Welt & Server", "Join/Leave Nachrichten", None),
    ("SupplyDropSpan", "int", 180, "Welt & Server", "Supply-Drop Intervall", None),
    ("EnablePredatorBossPal", "bool", True, "Welt & Server", "Predator Boss-Pals", None),
    ("ServerReplicatePawnCullDistance", "float", 15000.0, "Welt & Server", "Pawn-Cull Distanz", None),
    ("ChatPostLimitPerMinute", "int", 30, "Welt & Server", "Chat-Limit pro Minute", None),
    ("bEnableInvaderEnemy", "bool", True, "Welt & Server", "Invasoren aktiv", None),
    ("bActiveUNKO", "bool", False, "Welt & Server", "UNKO aktiv", None),
    ("DenyTechnologyList", "str", "", "Welt & Server", "Verbotene Technologien (komma-getrennt)", None),

    # === Crossplay & API ===
    ("CrossplayPlatforms", "multienum", ["Steam", "Xbox", "PS5", "Mac"], "Crossplay & API",
     "Crossplay-Plattformen", ["Steam", "Xbox", "PS5", "Mac"]),
    ("AdminPassword", "str", "", "Crossplay & API", "Admin-/RCON-Passwort", None),
    ("RCONEnabled", "bool", False, "Crossplay & API", "RCON aktiviert", None),
    ("RCONPort", "int", 25575, "Crossplay & API", "RCON Port", None),
    ("RESTAPIEnabled", "bool", False, "Crossplay & API", "REST-API aktiviert", None),
    ("RESTAPIPort", "int", 8212, "Crossplay & API", "REST-API Port", None),
    ("bShowPlayerList", "bool", False, "Crossplay & API", "Spielerliste oeffentlich", None),

    # === Steuerung ===
    ("bEnableAimAssistPad", "bool", True, "Steuerung", "Aim-Assist (Controller)", None),
    ("bEnableAimAssistKeyboard", "bool", False, "Steuerung", "Aim-Assist (Tastatur)", None),

    # === Globaler Palbox ===
    ("bAllowGlobalPalboxExport", "bool", True, "Palbox", "Globalen Palbox-Export erlauben", None),
    ("bAllowGlobalPalboxImport", "bool", False, "Palbox", "Globalen Palbox-Import erlauben", None),

    # === Stat-Verbesserungen ===
    ("bAllowEnhanceStat_Health", "bool", True, "Stat-Boost", "Leben verbesserbar", None),
    ("bAllowEnhanceStat_Attack", "bool", True, "Stat-Boost", "Angriff verbesserbar", None),
    ("bAllowEnhanceStat_Stamina", "bool", True, "Stat-Boost", "Ausdauer verbesserbar", None),
    ("bAllowEnhanceStat_Weight", "bool", True, "Stat-Boost", "Gewicht verbesserbar", None),
    ("bAllowEnhanceStat_WorkSpeed", "bool", True, "Stat-Boost", "Arbeitsgeschwindigkeit verbesserbar", None),

    # === Sonstiges ===
    ("EquipmentDurabilityDamageRate", "float", 1.0, "Sonstiges", "Ausruestungs-Verschleiss", None),
    ("ItemContainerForceMarkDirtyInterval", "float", 1.0, "Sonstiges", "Container Sync-Intervall", None),
    ("ItemCorruptionMultiplier", "float", 1.0, "Sonstiges", "Item-Verfall Multiplikator", None),
]


def secret_keys() -> set[str]:
    """Feldschlüssel, deren Werte nur mit `server.edit` im Klartext ausgeliefert
    werden. `AdminPassword` ist zugleich das RCON-Passwort — sonst könnten
    Viewer/Guest es über den Settings-Endpunkt auslesen.
    """
    return {"AdminPassword", "ServerPassword"}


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
    return {item[0]: item[2] for item in SCHEMA}


def _coerce(ftype: str, raw: str) -> Any:
    raw = raw.strip()
    if ftype == "bool":
        return raw.lower() == "true"
    if ftype == "int":
        try:
            return int(float(raw))
        except ValueError:
            return 0
    if ftype == "float":
        try:
            return float(raw)
        except ValueError:
            return 0.0
    if ftype == "str":
        if raw.startswith('"') and raw.endswith('"'):
            return raw[1:-1]
        return raw
    if ftype == "enum":
        return raw
    if ftype == "multienum":
        if raw.startswith("(") and raw.endswith(")"):
            inner = raw[1:-1].strip()
            if not inner:
                return []
            return [x.strip() for x in inner.split(",") if x.strip()]
        return []
    return raw


def _format(ftype: str, value: Any) -> str:
    if ftype == "bool":
        return "True" if bool(value) else "False"
    if ftype == "int":
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return "0"
    if ftype == "float":
        try:
            return f"{float(value):.6f}"
        except (TypeError, ValueError):
            return "0.000000"
    if ftype == "str":
        # Ein Anführungszeichen im Wert zerlegte die INI-Zeile (alles danach fiele
        # beim nächsten Lesen auf Standardwerte) — deshalb entfernen.
        s = "" if value is None else str(value).replace('"', "")
        return f'"{s}"'
    if ftype == "enum":
        return str(value) if value is not None else "None"
    if ftype == "multienum":
        if not isinstance(value, list):
            value = []
        return "(" + ",".join(str(v) for v in value) + ")"
    return str(value)


def _split_top_level(s: str) -> list[str]:
    """key=value Paare splitten, dabei Klammern und Quotes respektieren."""
    parts: list[str] = []
    depth = 0
    in_quote = False
    buf: list[str] = []
    for ch in s:
        if ch == '"':
            in_quote = not in_quote
            buf.append(ch)
        elif ch == "(" and not in_quote:
            depth += 1
            buf.append(ch)
        elif ch == ")" and not in_quote:
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0 and not in_quote:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def parse_option_settings(line: str) -> dict[str, str]:
    """Eine OptionSettings=(...)-Zeile in ein Roh-Dict {key: raw_value} parsen."""
    line = line.strip()
    if not line.startswith("OptionSettings="):
        return {}
    body = line[len("OptionSettings="):].strip()
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1]
    out: dict[str, str] = {}
    for part in _split_top_level(body):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def parse_ini(text: str) -> dict[str, Any]:
    """Komplette INI lesen und typisierte Werte zurueckgeben (Defaults fuer fehlende Keys)."""
    raw: dict[str, str] = {}
    for line in text.splitlines():
        if line.strip().startswith("OptionSettings="):
            raw = parse_option_settings(line)
            break
    result = defaults()
    for key, ftype, _default, _group, _label, _opts in SCHEMA:
        if key in raw:
            result[key] = _coerce(ftype, raw[key])
    return result


def serialize_ini(values: dict[str, Any]) -> str:
    """Werte als komplette PalWorldSettings.ini serialisieren."""
    parts: list[str] = []
    for key, ftype, default, _group, _label, _opts in SCHEMA:
        v = values.get(key, default)
        parts.append(f"{key}={_format(ftype, v)}")
    line = "OptionSettings=(" + ",".join(parts) + ")"
    return f"{INI_HEADER}\n{line}\n"
