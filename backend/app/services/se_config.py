"""Schema und XML-Serialisierung fuer SpaceEngineers-Dedicated.cfg.

Die Config ist eine .NET-XmlSerializer-XML (MyConfigDedicated). Das Panel
liest/schreibt nur bekannte Felder und laesst alles Uebrige unveraendert —
analog zur Factorio-Merge-Logik. Zusaetzlich verwaltet dieses Modul die
``<Mods>``-Sektion (ModItem-Eintraege mit Steam-Workshop-IDs).

Wichtig: Das Template-Startscript (command_template in space_engineers.yaml)
patcht bei jedem Start nur ``<IP>`` und ``<LoadWorld>`` — Settings und Mods
bleiben erhalten. Aenderungen wirken erst nach einem Server-Neustart.
"""

import base64
import hashlib
import os
import xml.etree.ElementTree as ET
from typing import Any

CONFIG_FILENAME = "SpaceEngineers-Dedicated.cfg"
INSTANCES_ROOT = "/appdata/space-engineers/instances"
COLLECTIONS_FILENAME = "nexus-collections.json"

_ROOT_TAG = "MyConfigDedicated"
_XML_DECL = '<?xml version="1.0" encoding="utf-8"?>\n'
_NS_ATTRS = {
    "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "xmlns:xsd": "http://www.w3.org/2001/XMLSchema",
}

# (key, type, default, group, label, options, secret)
# `key` ist der Element-Pfad in der XML; Punkte adressieren Kind-Elemente
# (z. B. "SessionSettings.MaxPlayers"). Felder, die in der cfg fehlen, zeigt
# das Panel mit dem Default und legt sie beim Speichern an.
SCHEMA: list[tuple[str, str, Any, str, str, list[str] | None, bool]] = [
    # === Allgemein ===
    ("ServerName", "str", "NexusPanel Space Engineers", "Allgemein", "Servername", None, False),
    ("WorldName", "str", "NexusWorld", "Allgemein",
     "Weltname (Aenderung erzeugt beim Neustart eine neue Welt)", None, False),
    ("SessionSettings.MaxPlayers", "int", 8, "Allgemein", "Max. Spieler", None, False),
    ("SessionSettings.GameMode", "enum", "Survival", "Allgemein", "Spielmodus",
     ["Survival", "Creative"], False),
    ("SessionSettings.OnlineMode", "enum", "PUBLIC", "Allgemein", "Sichtbarkeit",
     ["PUBLIC", "FRIENDS", "PRIVATE"], False),

    # === Spiel ===
    ("SessionSettings.EnvironmentHostility", "enum", "SAFE", "Spiel", "Umgebungsfeindlichkeit",
     ["SAFE", "NORMAL", "CATACLYSM", "CATACLYSM_UNREAL"], False),
    ("SessionSettings.AutoHealing", "bool", True, "Spiel", "Auto-Heilung", None, False),
    ("SessionSettings.WeaponsEnabled", "bool", True, "Spiel", "Waffen erlaubt", None, False),
    ("SessionSettings.CargoShipsEnabled", "bool", True, "Spiel", "Frachtschiffe", None, False),
    ("SessionSettings.ThrusterDamage", "bool", True, "Spiel", "Triebwerksschaden", None, False),
    ("SessionSettings.EnableCopyPaste", "bool", True, "Spiel", "Kopieren/Einfuegen (Creative)", None, False),
    ("SessionSettings.EnableSpectator", "bool", False, "Spiel", "Spectator-Modus", None, False),
    ("SessionSettings.AutoSaveInMinutes", "int", 10, "Spiel", "Autosave-Intervall (Minuten, 0 = aus)", None, False),
    ("PauseGameWhenEmpty", "bool", True, "Spiel", "Pausieren wenn leer", None, False),

    # === Multiplikatoren ===
    ("SessionSettings.InventorySizeMultiplier", "float", 3, "Multiplikatoren", "Inventargroesse", None, False),
    ("SessionSettings.AssemblerSpeedMultiplier", "float", 3, "Multiplikatoren", "Assembler-Geschwindigkeit", None, False),
    ("SessionSettings.AssemblerEfficiencyMultiplier", "float", 3, "Multiplikatoren", "Assembler-Effizienz", None, False),
    ("SessionSettings.RefinerySpeedMultiplier", "float", 3, "Multiplikatoren", "Raffinerie-Geschwindigkeit", None, False),
    ("SessionSettings.WelderSpeedMultiplier", "float", 2, "Multiplikatoren", "Schweiss-Geschwindigkeit", None, False),
    ("SessionSettings.GrinderSpeedMultiplier", "float", 2, "Multiplikatoren", "Schleif-Geschwindigkeit", None, False),
    ("SessionSettings.HarvestRatioMultiplier", "float", 1, "Multiplikatoren", "Ernte-Ertrag", None, False),
    ("SessionSettings.HackSpeedMultiplier", "float", 0.33, "Multiplikatoren", "Hack-Geschwindigkeit", None, False),
    ("SessionSettings.CharacterSpeedMultiplier", "float", 1, "Multiplikatoren", "Laufgeschwindigkeit", None, False),
    ("SessionSettings.BlocksInventorySizeMultiplier", "float", 1, "Multiplikatoren", "Block-Inventargroesse", None, False),
    ("SessionSettings.SpawnShipTimeMultiplier", "float", 0, "Multiplikatoren", "Respawnschiff-Wartezeit (0 = keine)", None, False),

    # === Welt & Voxel ===
    # ProceduralDensity steuert die prozeduralen Asteroiden und wirkt sehr wohl
    # nachtraeglich: MyProceduralWorldGenerator::LoadData liest den Wert bei
    # JEDEM Session-Load aus den SessionSettings des Welt-Saves und rechnet ihn
    # als Clamp(density * 2 - 1, -1, 1) in die Zelldichte um. Die Asteroiden
    # entstehen danach zur Laufzeit zellenweise rund um die Spieler.
    # Fehlt das Element im Save, ist der Wert 0 -> Zelldichte -1 -> keine
    # Asteroiden. Genau das war der Fehler bis 2026-07-28.
    #
    # AsteroidAmount (Top-Level, nicht SessionSettings) und ProceduralSeed
    # bleiben bewusst draussen: ersteres wirkt nur beim Erzeugen einer
    # Asteroiden-Welt, letzteres wuerde die Lage aller noch nicht generierten
    # Asteroiden gegen die bereits vorhandenen verschieben.
    ("SessionSettings.ProceduralDensity", "float", 0.35, "Welt & Voxel",
     "Asteroiden-Dichte (0 = keine, 0.35 = Standard der Star-System-Welt)", None, False),
    ("SessionSettings.PredefinedAsteroids", "bool", True, "Welt & Voxel", "Vorgefertigte Asteroiden", None, False),
    ("SessionSettings.EnableVoxelDestruction", "bool", True, "Welt & Voxel", "Voxel zerstoerbar", None, False),
    ("SessionSettings.StationVoxelSupport", "bool", False, "Welt & Voxel", "Stationen an Voxel verankert", None, False),
    ("SessionSettings.EnableVoxelHand", "bool", False, "Welt & Voxel", "Voxel-Hand (Creative)", None, False),
    ("SessionSettings.ViewDistance", "int", 15000, "Welt & Voxel", "Sichtweite (m)", None, False),

    # === Gegner ===
    ("SessionSettings.EnableSpiders", "bool", False, "Gegner", "Spinnen", None, False),
    ("SessionSettings.EnableWolfs", "bool", True, "Gegner", "Woelfe", None, False),
    ("SessionSettings.EnableDrones", "bool", True, "Gegner", "Drohnen", None, False),
    ("SessionSettings.MaxDrones", "int", 5, "Gegner", "Max. Drohnen", None, False),
    ("SessionSettings.EnableEncounters", "bool", True, "Gegner", "Zufallsbegegnungen", None, False),
    ("SessionSettings.EnablePlanetaryEncounters", "bool", True, "Gegner", "Planetare Begegnungen", None, False),
    ("SessionSettings.EnableContainerDrops", "bool", True, "Gegner", "Abwurfcontainer", None, False),

    # === Ueberleben ===
    ("SessionSettings.EnableOxygen", "bool", False, "Ueberleben", "Sauerstoff", None, False),
    ("SessionSettings.EnableOxygenPressurization", "bool", False, "Ueberleben", "Druckausgleich in Raeumen", None, False),
    ("SessionSettings.EnableJetpack", "bool", True, "Ueberleben", "Jetpack", None, False),
    ("SessionSettings.EnableRadiation", "bool", True, "Ueberleben", "Strahlung", None, False),
    ("SessionSettings.PermanentDeath", "bool", False, "Ueberleben", "Permanenter Tod", None, False),
    ("SessionSettings.EnableRespawnShips", "bool", True, "Ueberleben", "Respawn-Schiffe", None, False),
    ("SessionSettings.SpawnWithTools", "bool", True, "Ueberleben", "Werkzeug beim Spawn", None, False),
    ("SessionSettings.EnableSurvivalBuffs", "bool", True, "Ueberleben", "Survival-Buffs", None, False),
    ("SessionSettings.EnableAutorespawn", "bool", True, "Ueberleben", "Auto-Respawn", None, False),
    ("SessionSettings.EnableSpaceSuitRespawn", "bool", True, "Ueberleben", "Respawn im Raumanzug", None, False),

    # === Bau & Limits ===
    # BlockLimitsEnabled ist ein Enum des Spiels (MyBlockLimitsEnabledEnum).
    ("SessionSettings.BlockLimitsEnabled", "enum", "NONE", "Bau & Limits", "Blocklimits",
     ["NONE", "GLOBALLY", "PER_FACTION", "PER_PLAYER"], False),
    ("SessionSettings.MaxGridSize", "int", 50000, "Bau & Limits", "Max. Bloecke je Grid (0 = aus)", None, False),
    ("SessionSettings.MaxBlocksPerPlayer", "int", 100000, "Bau & Limits", "Max. Bloecke je Spieler", None, False),
    ("SessionSettings.TotalPCU", "int", 600000, "Bau & Limits", "PCU gesamt", None, False),
    ("SessionSettings.MaxFloatingObjects", "int", 56, "Bau & Limits", "Max. schwebende Objekte", None, False),
    ("SessionSettings.MaxFactionsCount", "int", 0, "Bau & Limits", "Max. Fraktionen (0 = unbegrenzt)", None, False),
    ("SessionSettings.EnableIngameScripts", "bool", True, "Bau & Limits", "Ingame-Skripte", None, False),
    ("SessionSettings.EnableResearch", "bool", False, "Bau & Limits", "Forschung noetig", None, False),
    ("SessionSettings.EnableSubgridDamage", "bool", False, "Bau & Limits", "Subgrid-Schaden", None, False),
    ("SessionSettings.DestructibleBlocks", "bool", True, "Bau & Limits", "Bloecke zerstoerbar", None, False),
    ("SessionSettings.EnableConvertToStation", "bool", True, "Bau & Limits", "Umwandeln in Station", None, False),
    ("SessionSettings.EnableSupergridding", "bool", False, "Bau & Limits", "Supergridding", None, False),

    # === Umwelt ===
    ("SessionSettings.EnableSunRotation", "bool", True, "Umwelt", "Sonnenrotation", None, False),
    ("SessionSettings.SunRotationIntervalMinutes", "float", 120, "Umwelt", "Tageslaenge (Minuten)", None, False),
    ("SessionSettings.WeatherSystem", "bool", True, "Umwelt", "Wettersystem", None, False),
    ("SessionSettings.WeatherLightingDamage", "bool", False, "Umwelt", "Blitzschaden", None, False),
    ("SessionSettings.EnvironmentDamageMultiplier", "float", 1, "Umwelt", "Umgebungsschaden", None, False),

    # === Wirtschaft ===
    ("SessionSettings.EnableEconomy", "bool", False, "Wirtschaft", "Wirtschaftssystem", None, False),
    ("SessionSettings.EnableBountyContracts", "bool", True, "Wirtschaft", "Kopfgeld-Auftraege", None, False),
    ("SessionSettings.EnablePcuTrading", "bool", True, "Wirtschaft", "PCU-Handel", None, False),
    ("SessionSettings.TradeFactionsCount", "int", 10, "Wirtschaft", "Handelsfraktionen", None, False),
    ("SessionSettings.ReputationDecayRate", "float", 0.5, "Wirtschaft", "Reputationsverfall", None, False),
    ("SessionSettings.EconomyTickInSeconds", "int", 600, "Wirtschaft", "Wirtschafts-Takt (Sekunden)", None, False),

    # === Aufraeumen ===
    ("SessionSettings.TrashRemovalEnabled", "bool", True, "Aufraeumen", "Trash-Entfernung", None, False),
    ("SessionSettings.VoxelTrashRemovalEnabled", "bool", False, "Aufraeumen", "Voxel-Trash entfernen", None, False),
    ("SessionSettings.BackpackDespawnTimer", "int", 5, "Aufraeumen", "Rucksack verschwindet nach (Minuten)", None, False),
    ("SessionSettings.PlayerInactivityThreshold", "float", 0, "Aufraeumen", "Spieler-Inaktivitaet (Tage, 0 = aus)", None, False),
    ("SessionSettings.RemoveOldIdentitiesH", "float", 0, "Aufraeumen", "Alte Identitaeten entfernen (Stunden, 0 = aus)", None, False),
    ("SessionSettings.MaxBackupSaves", "int", 5, "Aufraeumen", "Anzahl Backup-Saves", None, False),

    # === PvP ===
    ("SessionSettings.EnableFriendlyFire", "bool", True, "PvP", "Beschuss durch Verbuendete", None, False),
    ("SessionSettings.EnableTurretsFriendlyFire", "bool", False, "PvP", "Geschuetze treffen Verbuendete", None, False),
    ("SessionSettings.EnableTeamBalancing", "bool", False, "PvP", "Team-Balancing", None, False),
    ("SessionSettings.InfiniteAmmo", "bool", False, "PvP", "Unendlich Munition", None, False),

    # === Performance ===
    ("SessionSettings.SyncDistance", "int", 3000, "Performance", "Sync-Distanz (m)", None, False),
    ("SessionSettings.PhysicsIterations", "int", 8, "Performance", "Physik-Iterationen", None, False),
    ("SessionSettings.SimplifiedSimulation", "bool", False, "Performance", "Vereinfachte Simulation", None, False),
    ("SessionSettings.AdaptiveSimulationQuality", "bool", True, "Performance", "Adaptive Simulationsqualitaet", None, False),
    ("SessionSettings.EnableSelectivePhysicsUpdates", "bool", False, "Performance", "Selektive Physik-Updates", None, False),

    # --- Ergaenzung 2026-12-01: weitere Felder der aktuellen Spielversion ---
    # Typ und Default stammen aus MyObjectBuilder_SessionSettings bzw.
    # MyConfigDedicatedData (VRage.Game.dll, Build vom 28.11.2026): ein Komma-
    # wert in einem Int32-Feld macht die cfg unlesbar. Bewusst NICHT im Panel:
    # ResetOwnership, EnableSaving, WorldSizeKm, MinimumWorldSize (koennen
    # Besitz/Welt zerstoeren), ProceduralSeed/RandomizeSeed, Generator-
    # Versionen, Scenario*, TrashFlagsValue (Bitmaske), BlockTypeLimits und
    # SuppressedWarnings (verschachtelt), LimitBlocksBy, Konsolen-Felder.
    # Top-Level-Felder (ohne "SessionSettings.") liest der Server direkt aus
    # der cfg; sie brauchen keinen Sync in den Welt-Save.
    # === Spiel (Ergaenzung) ===
    ("SessionSettings.Enable3rdPersonView", "bool", True, "Spiel", "Third-Person-Ansicht", None, False),
    ("SessionSettings.EnableRecoil", "bool", True, "Spiel", "Waffen-Rueckstoss", None, False),
    ("SessionSettings.RealisticSound", "bool", False, "Spiel", "Realistischer Sound", None, False),
    ("SessionSettings.ShowPlayerNamesOnHud", "bool", True, "Spiel", "Spielernamen im HUD", None, False),
    ("SessionSettings.EnableGoodBotHints", "bool", True, "Spiel", "Good.bot-Hinweise", None, False),
    ("SessionSettings.StartInRespawnScreen", "bool", False, "Spiel", "Start im Respawn-Bildschirm", None, False),
    ("SessionSettings.EnableJumpSignatures", "bool", True, "Spiel", "Sprungsignaturen", None, False),
    ("SessionSettings.AllowDampeningToHostileGrids", "bool", False, "Spiel",
     "Daempfer an feindlichen Grids ausrichten", None, False),
    ("SessionSettings.BlueprintShare", "bool", True, "Spiel", "Blueprints teilen", None, False),
    ("SessionSettings.BlueprintShareTimeout", "int", 30, "Spiel",
     "Blueprints teilen: Wartezeit (Sekunden)", None, False),
    ("SessionSettings.EnableRemoteBlockRemoval", "bool", True, "Spiel",
     "Bloecke aus der Ferne entfernen", None, False),
    ("SessionSettings.AdjustableMaxVehicleSpeed", "bool", True, "Spiel",
     "Einstellbare Rad-Hoechstgeschwindigkeit", None, False),
    ("SessionSettings.ScrapEnabled", "bool", False, "Spiel", "Schrott beim Zerstoeren von Bloecken", None, False),

    # === Welt & Voxel (Ergaenzung) ===
    ("SessionSettings.MaxPlanets", "int", 99, "Welt & Voxel", "Max. Planeten", None, False),
    ("SessionSettings.DepositsCountCoefficient", "float", 2, "Welt & Voxel",
     "Erzvorkommen: Anzahl-Faktor (wirkt nur in unberuehrtem Gestein)", None, False),
    ("SessionSettings.DepositSizeDenominator", "float", 30, "Welt & Voxel",
     "Erzvorkommen: Groessen-Teiler (wirkt nur in unberuehrtem Gestein)", None, False),

    # === Gegner (Ergaenzung) ===
    ("SessionSettings.TotalBotLimit", "int", 32, "Gegner", "Max. Bots gesamt", None, False),
    ("SessionSettings.PiratePCU", "int", 25000, "Gegner", "PCU-Budget der Piraten", None, False),
    ("SessionSettings.MinDropContainerRespawnTime", "int", 5, "Gegner",
     "Abwurfcontainer: Abstand min. (Minuten)", None, False),
    ("SessionSettings.MaxDropContainerRespawnTime", "int", 20, "Gegner",
     "Abwurfcontainer: Abstand max. (Minuten)", None, False),
    ("SessionSettings.NPCGridClaimTimeLimit", "int", 120, "Gegner", "NPC-Grids uebernehmen: Zeitlimit", None, False),

    # === Begegnungen (Ergaenzung) ===
    ("SessionSettings.EncounterDensity", "float", 0.35, "Begegnungen", "Dichte der Zufallsbegegnungen", None, False),
    ("SessionSettings.GlobalEncounterPCU", "int", 25000, "Begegnungen",
     "Globale Begegnungen: PCU-Budget", None, False),
    ("SessionSettings.GlobalEncounterCap", "int", 1, "Begegnungen", "Globale Begegnungen: gleichzeitig", None, False),
    ("SessionSettings.GlobalEncounterTimer", "int", 15, "Begegnungen",
     "Globale Begegnungen: Abstand (Minuten)", None, False),
    ("SessionSettings.GlobalEncounterEnableRemovalTimer", "bool", True, "Begegnungen",
     "Globale Begegnungen: automatisch entfernen", None, False),
    ("SessionSettings.GlobalEncounterMinRemovalTimer", "int", 90, "Begegnungen",
     "Globale Begegnungen: entfernen fruehestens nach (Minuten)", None, False),
    ("SessionSettings.GlobalEncounterMaxRemovalTimer", "int", 180, "Begegnungen",
     "Globale Begegnungen: entfernen spaetestens nach (Minuten)", None, False),
    ("SessionSettings.GlobalEncounterRemovalTimeClock", "int", 30, "Begegnungen",
     "Globale Begegnungen: Entfernen-Countdown", None, False),
    ("SessionSettings.PlanetaryEncounterTimerFirst", "float", 5, "Begegnungen",
     "Planetare Begegnungen: erste nach (Minuten)", None, False),
    ("SessionSettings.PlanetaryEncounterTimerMin", "float", 15, "Begegnungen",
     "Planetare Begegnungen: Abstand min. (Minuten)", None, False),
    ("SessionSettings.PlanetaryEncounterTimerMax", "float", 30, "Begegnungen",
     "Planetare Begegnungen: Abstand max. (Minuten)", None, False),
    ("SessionSettings.PlanetaryEncounterDespawnTimeout", "float", 120, "Begegnungen",
     "Planetare Begegnungen: Despawn-Timeout", None, False),
    ("SessionSettings.PlanetaryEncounterDesiredSpawnRange", "int", 6000, "Begegnungen",
     "Planetare Begegnungen: Spawn-Entfernung (m)", None, False),
    ("SessionSettings.PlanetaryEncounterPresenceRange", "int", 20000, "Begegnungen",
     "Planetare Begegnungen: Praesenz-Reichweite (m)", None, False),
    ("SessionSettings.PlanetaryEncounterExistingStructuresRange", "int", 7000, "Begegnungen",
     "Planetare Begegnungen: Abstand zu Bauten (m)", None, False),
    ("SessionSettings.PlanetaryEncounterAreaLockdownRange", "int", 10000, "Begegnungen",
     "Planetare Begegnungen: Sperrbereich (m)", None, False),

    # === Ueberleben (Ergaenzung) ===
    ("SessionSettings.FoodConsumptionRate", "float", 0, "Ueberleben", "Nahrungsverbrauch (0 = aus)", None, False),
    ("SessionSettings.SolarRadiationIntensity", "float", 0, "Ueberleben",
     "Sonnenstrahlung (Staerke, 0 = aus)", None, False),
    ("SessionSettings.EnableReducedStatsOnRespawn", "bool", True, "Ueberleben",
     "Reduzierte Werte nach Respawn", None, False),
    ("SessionSettings.RespawnShipDelete", "bool", True, "Ueberleben",
     "Respawn-Schiff nach Verlassen loeschen", None, False),
    ("SessionSettings.OptimalSpawnDistance", "float", 16000, "Ueberleben",
     "Spawn-Abstand zu anderen Spielern (m)", None, False),
    ("SessionSettings.ResetForageableItems", "bool", True, "Ueberleben",
     "Sammelbare Pflanzen wachsen nach", None, False),
    ("SessionSettings.ResetForageableItemsTimeM", "int", 30, "Ueberleben",
     "Sammelbare Pflanzen: nachwachsen nach (Minuten)", None, False),
    ("SessionSettings.ResetForageableItemsDistance", "int", 3000, "Ueberleben",
     "Sammelbare Pflanzen: Mindestabstand zu Spielern (m)", None, False),

    # === Bau & Limits (Ergaenzung) ===
    ("SessionSettings.ExperimentalMode", "bool", False, "Bau & Limits", "Experimental-Modus", None, False),
    ("SessionSettings.EnableScripterRole", "bool", False, "Bau & Limits",
     "Scripter-Rolle (nur Scripter aendern Skripte)", None, False),
    ("SessionSettings.EnableUnsafePistonImpulses", "bool", False, "Bau & Limits",
     "Unsichere Kolben-Kraefte", None, False),
    ("SessionSettings.EnableUnsafeRotorTorques", "bool", False, "Bau & Limits",
     "Unsichere Rotor-Drehmomente", None, False),
    ("SessionSettings.EnableShareInertiaTensor", "bool", False, "Bau & Limits",
     "Traegheitstensor teilen (experimentell)", None, False),
    ("SessionSettings.MaxProductionQueueLength", "int", 50, "Bau & Limits",
     "Max. Laenge der Produktionswarteschlange", None, False),
    ("SessionSettings.BroadcastControllerMaxOfflineTransmitDistance", "int", 200, "Bau & Limits",
     "Broadcast-Controller: Reichweite bei Offline-Besitzer (m)", None, False),

    # === Grid-Speicher (Ergaenzung) ===
    ("SessionSettings.GridStorageMaxPerPlayer", "int", 100, "Grid-Speicher",
     "Max. eingelagerte Grids je Spieler", None, False),
    ("SessionSettings.GridStorageQueueLimit", "int", 1, "Grid-Speicher",
     "Abruf-Warteschlange je Spieler", None, False),
    ("SessionSettings.GridStorageAllowsInventory", "bool", False, "Grid-Speicher",
     "Einlagern mit Inventar erlaubt", None, False),
    ("SessionSettings.GridStorageMaxDistance", "float", 0, "Grid-Speicher", "Max. Entfernung", None, False),
    ("SessionSettings.GridStorageCombatCooldown", "int", 60, "Grid-Speicher", "Sperre nach Kampf", None, False),
    ("SessionSettings.GridStorageRetrievalTimeMinMinutes", "float", 2, "Grid-Speicher",
     "Abrufzeit min. (Minuten)", None, False),
    ("SessionSettings.GridStorageRetrievalTimeMaxMinutes", "float", 30, "Grid-Speicher",
     "Abrufzeit max. (Minuten)", None, False),
    ("SessionSettings.GridStorageRetrievalTimeMultiplier", "float", 1, "Grid-Speicher",
     "Abrufzeit-Multiplikator", None, False),
    ("SessionSettings.GridStorageMinutesPerPCU", "float", 0.0005, "Grid-Speicher",
     "Abrufzeit je PCU (Minuten)", None, False),
    ("SessionSettings.GridStorageMinutesPerKm", "float", 0.004, "Grid-Speicher",
     "Abrufzeit je km (Minuten)", None, False),
    ("SessionSettings.GridStorageExpediteFactor", "float", 0.5, "Grid-Speicher",
     "Beschleunigen: Faktor", None, False),
    ("SessionSettings.GridStorageExpediteCostPerSecond", "float", 1000, "Grid-Speicher",
     "Beschleunigen: Kosten je Sekunde", None, False),

    # === Umwelt (Ergaenzung) ===
    ("SessionSettings.FloraDensityMultiplier", "float", 1, "Umwelt", "Pflanzendichte", None, False),

    # === Aufraeumen (Ergaenzung) ===
    ("SessionSettings.BlockCountThreshold", "int", 20, "Aufraeumen",
     "Trash: Grids unter dieser Blockzahl", None, False),
    ("SessionSettings.PlayerDistanceThreshold", "float", 500, "Aufraeumen",
     "Trash: Mindestabstand zu Spielern (m)", None, False),
    ("SessionSettings.OptimalGridCount", "int", 0, "Aufraeumen",
     "Trash: optimale Grid-Anzahl (0 = aus)", None, False),
    ("SessionSettings.StopGridsPeriodMin", "int", 15, "Aufraeumen",
     "Treibende Grids anhalten nach (Minuten)", None, False),
    ("SessionSettings.PlayerCharacterRemovalThreshold", "int", 15, "Aufraeumen",
     "Spielerfigur entfernen nach (Minuten offline)", None, False),
    ("SessionSettings.VoxelPlayerDistanceThreshold", "float", 5000, "Aufraeumen",
     "Voxel-Trash: Abstand zu Spielern (m)", None, False),
    ("SessionSettings.VoxelGridDistanceThreshold", "float", 5000, "Aufraeumen",
     "Voxel-Trash: Abstand zu Grids (m)", None, False),
    ("SessionSettings.VoxelAgeThreshold", "int", 24, "Aufraeumen",
     "Voxel-Trash: Mindestalter (Minuten)", None, False),
    ("SessionSettings.AFKTimeountMin", "int", 0, "Aufraeumen", "AFK-Kick nach (Minuten, 0 = aus)", None, False),
    ("SessionSettings.TemporaryContainers", "bool", True, "Aufraeumen",
     "Temporaere Container (Frachtbeutel)", None, False),
    ("SessionSettings.MaxCargoBags", "int", 100, "Aufraeumen", "Max. Frachtbeutel", None, False),
    ("SessionSettings.TrashCleanerCargoBagsMaxLiveTime", "int", 30, "Aufraeumen",
     "Frachtbeutel verschwinden nach (Minuten)", None, False),

    # === PvP (Ergaenzung) ===
    ("SessionSettings.EnemyTargetIndicatorDistance", "float", 20, "PvP",
     "Feind-Zielmarkierung: Distanz (m)", None, False),
    ("SessionSettings.EnableFactionPlayerNames", "bool", False, "PvP",
     "Spielernamen der Fraktion anzeigen", None, False),
    ("SessionSettings.EnableFactionVoiceChat", "bool", False, "PvP", "Fraktions-Sprachchat", None, False),
    ("SessionSettings.EnableMatchComponent", "bool", False, "PvP", "Match-Modus", None, False),
    ("SessionSettings.PreMatchDuration", "float", 0, "PvP", "Match: Vorlauf (Minuten)", None, False),
    ("SessionSettings.MatchDuration", "float", 0, "PvP", "Match: Dauer (Minuten)", None, False),
    ("SessionSettings.PostMatchDuration", "float", 0, "PvP", "Match: Nachlauf (Minuten)", None, False),
    ("SessionSettings.MatchRestartWhenEmptyTime", "int", 0, "PvP",
     "Match: Neustart bei leerem Server nach (Minuten, 0 = aus)", None, False),
    ("SessionSettings.EnableTeamScoreCounters", "bool", True, "PvP", "Match: Team-Punktezaehler", None, False),
    ("SessionSettings.CanJoinRunning", "bool", False, "PvP", "Match: Beitritt waehrend des Spiels", None, False),

    # === Server & Chat (Ergaenzung) ===
    ("SessionSettings.FamilySharing", "bool", True, "Server & Chat", "Steam-Familienfreigabe erlauben", None, False),
    ("SessionSettings.OffensiveWordsFiltering", "bool", False, "Server & Chat", "Wortfilter im Chat", None, False),
    ("MessageOfTheDay", "str", "", "Server & Chat", "Nachricht des Tages", None, False),
    ("MessageOfTheDayUrl", "str", "", "Server & Chat", "Nachricht des Tages: Link", None, False),
    ("ChatAntiSpamEnabled", "bool", True, "Server & Chat", "Chat-Spamschutz", None, False),
    ("SameMessageTimeout", "int", 30, "Server & Chat",
     "Spamschutz: gleiche Nachricht erst wieder nach (Sekunden)", None, False),
    ("SpamMessagesTime", "float", 0.5, "Server & Chat",
     "Spamschutz: Mindestabstand zwischen Nachrichten (Sekunden)", None, False),
    ("SpamMessagesTimeout", "int", 60, "Server & Chat", "Spamschutz: Sperre (Sekunden)", None, False),
    ("SaveChatToLog", "bool", False, "Server & Chat", "Chat ins Log schreiben", None, False),
    ("AutodetectDependencies", "bool", True, "Server & Chat", "Mod-Abhaengigkeiten automatisch laden", None, False),
    ("VerboseNetworkLogging", "bool", False, "Server & Chat", "Ausfuehrliches Netzwerk-Log", None, False),
]


def synced_session_tags() -> list[str]:
    """SessionSettings-Tags, die das Startscript in den Welt-Save syncen muss.

    Der Welt-Save gewinnt gegen die cfg — ein Feld, das hier fehlt, erscheint
    im Panel und bleibt trotzdem wirkungslos. `start.sh` traegt dieselbe Liste
    hartcodiert (Shell-Script im Template, kein Zugriff auf Python); der Test
    `check_se_settings_sync` haelt beide Seiten deckungsgleich.
    """
    return [
        key.split(".", 1)[1] for key, *_ in SCHEMA if key.startswith("SessionSettings.")
    ]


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
    return {item[0]: item[2] for item in SCHEMA}


def _parse_root(text: str) -> ET.Element:
    root = ET.fromstring(text)
    if root.tag != _ROOT_TAG:
        raise ValueError(f"Unerwartetes Root-Element: {root.tag}")
    return root


def _find_path(root: ET.Element, path: str) -> ET.Element | None:
    current = root
    for part in path.split("."):
        nxt = current.find(part)
        if nxt is None:
            return None
        current = nxt
    return current


def _coerce(value: Any, ftype: str, fallback: Any) -> Any:
    try:
        if ftype == "bool":
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("true", "1", "yes", "on")
        if ftype == "int":
            if isinstance(value, bool):
                return fallback
            # .NET liest alle int-Felder als Int32 — ein Ueberlauf macht die
            # ganze cfg unlesbar und der Server startet nicht mehr.
            return max(-(2**31), min(2**31 - 1, int(value)))
        if ftype == "float":
            if isinstance(value, bool):
                return fallback
            return float(value)
        return "" if value is None else str(value)
    except (TypeError, ValueError):
        return fallback


def _to_xml_text(value: Any, ftype: str) -> str:
    """Wert im .NET-XmlSerializer-Format ausgeben (bool klein, float kompakt)."""
    if ftype == "bool":
        return "true" if value else "false"
    if ftype == "float":
        f = float(value)
        return str(int(f)) if f == int(f) else repr(f)
    return str(value)


def parse_settings(text: str) -> dict[str, Any]:
    """Config-XML in ein flaches {key: wert}-Dict ueberfuehren.

    Fehlende Elemente werden mit den Schema-Defaults aufgefuellt, damit das
    Frontend immer ein vollstaendiges Formular rendern kann.
    """
    try:
        root = _parse_root(text)
    except (ET.ParseError, ValueError):
        return defaults()

    out: dict[str, Any] = {}
    for key, ftype, default, _g, _l, _o, _s in SCHEMA:
        el = _find_path(root, key)
        raw = None if el is None else (el.text or "").strip()
        out[key] = default if raw in (None, "") else _coerce(raw, ftype, default)
    return out


def _serialize(root: ET.Element) -> str:
    """Root-Element zurueck zu Text; xsd/xsi-Deklarationen wiederherstellen.

    ElementTree verwirft ungenutzte Namespace-Deklarationen beim Parsen —
    fuer .NET sind sie zwar optional, wir stellen sie aber der Vollstaendigkeit
    halber wieder her.
    """
    for attr, uri in _NS_ATTRS.items():
        if attr not in root.attrib:
            root.set(attr, uri)
    return _XML_DECL + ET.tostring(root, encoding="unicode") + "\n"


def merge_settings(original: str, values: dict[str, Any]) -> str:
    """Werte in die bestehende Config-XML einpflegen.

    Nur bekannte Schema-Keys werden geschrieben; alle uebrigen Elemente
    (LoadWorld, Mods, PremadeCheckpointPath, …) bleiben unveraendert.
    Fehlt ein Element, wird es angelegt (SessionSettings-Kinder werden
    angehaengt — .NET liest das tolerant).
    """
    root = _parse_root(original)
    known = {item[0]: item for item in SCHEMA}
    for key, value in (values or {}).items():
        spec = known.get(key)
        if spec is None:
            continue  # unbekannte Keys ignorieren statt durchreichen
        coerced = _coerce(value, spec[1], spec[2])
        parts = key.split(".")
        current = root
        for part in parts:
            nxt = current.find(part)
            if nxt is None:
                nxt = ET.SubElement(current, part)
            current = nxt
        current.text = _to_xml_text(coerced, spec[1])
    return _serialize(root)


# ---------------------------------------------------------------------------
# Beitrittspasswort
# ---------------------------------------------------------------------------
#
# SE speichert das Server-Passwort nie im Klartext, sondern als
# ``<ServerPasswordHash>`` + ``<ServerPasswordSalt>``. Keen dokumentiert das
# Verfahren nicht (alle Hoster lassen Nutzer Hash+Salt aus dem Windows-Tool
# kopieren). Die Parameter sind deshalb aus dem CIL von
# ``Sandbox.Game.dll`` gelesen (``MyConfigDedicated`1::SetPassword``):
#
#   Convert.ToBase64String(
#       new Rfc2898DeriveBytes(password, salt, 10000).GetBytes(20))
#
# also PBKDF2-HMAC-SHA1, **10 000** Iterationen, 20 Byte Hash, Base64.
# Das Salt kommt aus ``GenerateSalt()``: 16 Zufallsbytes, ebenfalls Base64.
# ``Rfc2898DeriveBytes(string, ...)`` kodiert das Passwort als UTF-8.
#
# ACHTUNG: Der Wert stand bis 2026-07-28 auf 1000 (geraten). Damit war jeder
# erzeugte Hash falsch und SE wies das Passwort als ungueltig ab. Nicht ohne
# neuen CIL-Beleg wieder aendern.

_PBKDF2_ITERATIONS = 10000
_PBKDF2_LENGTH = 20
_SALT_BYTES = 16


def compute_password_hash(password: str, salt: bytes) -> str:
    """Passwort-Hash im SE-Format (Base64) berechnen."""
    digest = hashlib.pbkdf2_hmac(
        "sha1", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS, _PBKDF2_LENGTH
    )
    return base64.b64encode(digest).decode()


def has_password(text: str) -> bool:
    """True, wenn ein Beitrittspasswort gesetzt ist."""
    try:
        root = _parse_root(text)
    except (ET.ParseError, ValueError):
        return False
    el = root.find("ServerPasswordHash")
    return el is not None and bool((el.text or "").strip())


def set_password(text: str, password: str | None) -> str:
    """Beitrittspasswort setzen (neues Salt) oder mit ``None``/"" entfernen."""
    root = _parse_root(text)

    def _el(tag: str) -> ET.Element:
        found = root.find(tag)
        if found is None:
            found = ET.SubElement(root, tag)
        return found

    hash_el = _el("ServerPasswordHash")
    salt_el = _el("ServerPasswordSalt")

    if not password:
        hash_el.text = None
        salt_el.text = None
    else:
        salt = os.urandom(_SALT_BYTES)
        hash_el.text = compute_password_hash(password, salt)
        salt_el.text = base64.b64encode(salt).decode()
    return _serialize(root)


# ---------------------------------------------------------------------------
# Remote API + Administratoren
# ---------------------------------------------------------------------------

def parse_remote_api(text: str) -> dict[str, Any]:
    """Remote-API-Konfiguration aus der cfg lesen: {enabled, key, port}."""
    try:
        root = _parse_root(text)
    except (ET.ParseError, ValueError):
        return {"enabled": False, "key": "", "port": 8080}
    enabled_el = root.find("RemoteApiEnabled")
    key_el = root.find("RemoteSecurityKey")
    port_el = root.find("RemoteApiPort")
    try:
        port = int((port_el.text or "").strip()) if port_el is not None else 8080
    except ValueError:
        port = 8080
    return {
        "enabled": enabled_el is not None and (enabled_el.text or "").strip().lower() == "true",
        "key": (key_el.text or "").strip() if key_el is not None else "",
        "port": port,
    }


def parse_id_list(text: str, tag: str) -> list[str]:
    """SteamID64-Liste aus ``<Administrators>`` bzw. ``<Banned>`` lesen."""
    try:
        root = _parse_root(text)
    except (ET.ParseError, ValueError):
        return []
    list_el = root.find(tag)
    if list_el is None:
        return []
    out = []
    for child in list_el:
        sid = (child.text or "").strip()
        if sid:
            out.append(sid)
    return out


def set_id_list(text: str, tag: str, steam_ids: list[str]) -> str:
    """``<Administrators>``/``<Banned>`` komplett neu setzen (XmlSerializer:
    ``List<ulong>``/``List<string>`` → gleichnamige Kind-Elemente)."""
    root = _parse_root(text)
    list_el = root.find(tag)
    if list_el is None:
        list_el = ET.SubElement(root, tag)
    # Kind-Element-Namen der Originaldatei beibehalten (Keen nutzt je nach
    # Feld <string> oder <unsignedLong>); sonst Default <string>.
    child_tag = "string"
    for child in list_el:
        child_tag = child.tag
        break
    for child in list(list_el):
        list_el.remove(child)
    list_el.text = None
    for sid in steam_ids:
        sid = str(sid).strip()
        if not sid.isdigit():
            continue
        ET.SubElement(list_el, child_tag).text = sid
    return _serialize(root)


def parse_admins(text: str) -> list[str]:
    return parse_id_list(text, "Administrators")


def set_admins(text: str, steam_ids: list[str]) -> str:
    return set_id_list(text, "Administrators", steam_ids)


def parse_banned(text: str) -> list[str]:
    return parse_id_list(text, "Banned")


def set_banned(text: str, steam_ids: list[str]) -> str:
    return set_id_list(text, "Banned", steam_ids)


# ---------------------------------------------------------------------------
# Mods-Sektion
# ---------------------------------------------------------------------------

def parse_mods(text: str) -> list[dict[str, str]]:
    """``<Mods>``-Sektion als Liste ``[{"id": ..., "name": ...}]`` lesen."""
    try:
        root = _parse_root(text)
    except (ET.ParseError, ValueError):
        return []
    mods_el = root.find("Mods")
    if mods_el is None:
        return []
    out: list[dict[str, str]] = []
    for item in mods_el.findall("ModItem"):
        fid_el = item.find("PublishedFileId")
        fid = (fid_el.text or "").strip() if fid_el is not None else ""
        if not fid:
            continue
        out.append({
            "id": fid,
            "name": item.get("FriendlyName") or f"Mod {fid}",
        })
    return out


def set_mods(text: str, mods: list[dict[str, str]]) -> str:
    """``<Mods>``-Sektion komplett aus der uebergebenen Liste neu aufbauen.

    Format je Eintrag (Keen-Konvention):
      <ModItem FriendlyName="...">
        <Name>1234567.sbm</Name>
        <PublishedFileId>1234567</PublishedFileId>
        <PublishedServiceName>Steam</PublishedServiceName>
      </ModItem>
    """
    root = _parse_root(text)
    mods_el = root.find("Mods")
    if mods_el is None:
        mods_el = ET.SubElement(root, "Mods")
    for child in list(mods_el):
        mods_el.remove(child)
    mods_el.text = None
    for mod in mods:
        fid = str(mod["id"]).strip()
        if not fid.isdigit():
            continue
        item = ET.SubElement(mods_el, "ModItem")
        item.set("FriendlyName", str(mod.get("name") or f"Mod {fid}"))
        ET.SubElement(item, "Name").text = f"{fid}.sbm"
        ET.SubElement(item, "PublishedFileId").text = fid
        ET.SubElement(item, "PublishedServiceName").text = "Steam"
    return _serialize(root)
