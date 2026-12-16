#!/bin/sh
# Startscript der Space-Engineers-Templates.
#
# Ein Script fuer beide Varianten: space_engineers (Proton-Wine 11 + fsync,
# Image aus images/space-engineers-ng) und space_engineers_wine (Wine 9,
# Ausweich-Variante). Die Laufzeit kommt aus dem Image; hier stehen Update,
# Config-, Mod- und Admin-Sync sowie Start und sauberes Beenden des Servers.
# Die Kopie unter space_engineers_wine/scripts/ muss identisch bleiben
# (tests/test_se_templates.py).
#
# Laeuft via `/bin/sh -c` als Container-Entrypoint (das Image-Entrypoint
# wird ersetzt, siehe template.yaml -> command_file). Deshalb POSIX sh,
# kein Bash.
#
# Warum ueberhaupt ein eigenes Script: das Image erwartet eine vom Nutzer
# bereitgestellte SpaceEngineers-Dedicated.cfg in der Instanz. Ohne sie
# bricht der Server mit "Premade world not found" ab.
#
# Ein file-Platzhalter (doppelte geschweifte Klammern, siehe Wiki unter
# "Bundle-Aufbau") zieht beim Laden des Templates eine Bundle-Datei
# woertlich hier hinein — die Default-Config steht deshalb als echte
# XML-Datei unter files/ und nicht als Heredoc mitten im Script.
# Achtung: der Platzhalter wirkt ueberall im Script, auch in Kommentaren.

set -u
GAME_DIR=/appdata/space-engineers/SpaceEngineersDedicated
INST=$(printf '%s' "${INSTANCE_NAME:-NexusSE}" | tr -cd 'A-Za-z0-9_-')
[ -n "$INST" ] || INST=NexusSE
INSTANCE_DIR=/appdata/space-engineers/instances/$INST
CFG=$INSTANCE_DIR/SpaceEngineers-Dedicated.cfg
echo "[nexus] Installiere/aktualisiere Space Engineers Dedicated Server (SteamCMD)"
SE_EXE=$GAME_DIR/DedicatedServer64/SpaceEngineersDedicated.exe
SE_MANIFEST=$GAME_DIR/steamapps/appmanifest_298740.acf

steamcmd_run() {
  # Plattform VOR dem Login setzen: steht sie dahinter, scheitert der erste Lauf
  # eines frischen SteamCMD mit "Missing configuration" (im NG-Image bei jedem
  # neu erstellten Container, weil SteamCMD dort im Image liegt).
  /usr/games/steamcmd +@sSteamCmdForcePlatformType windows +force_install_dir $GAME_DIR \
    +login anonymous +app_update 298740 ${1:-} +quit || true
}

# Einen numerischen Wert aus dem Appmanifest lesen (StateFlags, buildid,
# TargetBuildID). Rueckgabe 1, wenn es das Manifest nicht gibt.
manifest_value() {
  [ -f "$SE_MANIFEST" ] || return 1
  sed -n "s/.*\"$1\"[^\"]*\"\([0-9]*\)\".*/\1/p" "$SE_MANIFEST" | head -n 1
}

# Bit 2 der StateFlags = "Update Required". Fehlendes Manifest zaehlt
# ebenfalls als offenes Update. Nur darauf ist Verlass: SteamCMD liefert
# auch nach einem gescheiterten Lauf eine intakte .exe, der Exitcode geht
# im Wrapper unter, und "Success!" steht dann trotzdem nicht im Log.
update_pending() {
  SF=$(manifest_value StateFlags) || return 0
  [ -n "$SF" ] || return 0
  [ $((SF & 2)) -ne 0 ]
}

i=1
while [ $i -le 3 ]; do
  steamcmd_run
  if [ -f "$SE_EXE" ] && ! update_pending; then
    break
  fi
  # Haeufigster Fall: die .exe liegt da, aber das Update kam nicht durch.
  # Ursache ist in aller Regel das abgelaufene *installierte* Manifest, das
  # Steam fuer die Delta-Berechnung anfordert — anonym gibt Valve dafuer
  # keinen Manifest Request Code mehr heraus ("Access Denied" im
  # content_log.txt, im Containerlog nur "state is 0x6 after update job",
  # gemeldet als "No connection"). Ohne Manifest verzichtet Steam auf das
  # Delta; "validate" behaelt vorhandene Dateien per Pruefsumme, es laedt
  # nur die tatsaechliche Differenz statt der vollen ~8 GB.
  if [ -f "$SE_EXE" ] && [ -f "$SE_MANIFEST" ]; then
    echo "[nexus] Update haengt (StateFlags $(manifest_value StateFlags), installiert $(manifest_value buildid), Ziel $(manifest_value TargetBuildID)) - erzwinge Voll-Abgleich"
    mv "$SE_MANIFEST" "$SE_MANIFEST.stale-$(date +%Y%m%d-%H%M%S)"
    # Hoechstens drei dieser Altmanifeste behalten.
    ls -1t "$SE_MANIFEST".stale-* 2>/dev/null | tail -n +4 | while read -r old; do rm -f "$old"; done
    steamcmd_run validate
    if [ -f "$SE_EXE" ] && ! update_pending; then
      break
    fi
  fi
  echo "[nexus] SteamCMD-Versuch $i ohne Erfolg - erneuter Versuch in 10s"
  i=$((i+1))
  sleep 10
done

if [ ! -f "$SE_EXE" ]; then
  echo "[nexus] FEHLER: Installation via SteamCMD fehlgeschlagen"
  exit 1
fi
# Der Server startet auch mit altem Build weiter — ein Steam-Ausfall soll ihn
# nicht offline nehmen. Aber er sagt es deutlich, statt es zu verschlucken.
if update_pending; then
  echo "[nexus] ================================================================"
  echo "[nexus] WARNUNG: Update NICHT eingespielt. Der Server startet mit dem"
  echo "[nexus] alten Build $(manifest_value buildid) (Ziel: $(manifest_value TargetBuildID))."
  echo "[nexus] Ursache siehe content_log.txt unter /root/Steam/logs bzw. /root/.local/share/Steam/logs"
  echo "[nexus] ================================================================"
else
  echo "[nexus] Space Engineers ist aktuell (Build $(manifest_value buildid))"
fi
mkdir -p "$INSTANCE_DIR/Saves"
if [ ! -f "$CFG" ]; then
  echo "[nexus] Keine Instanz-Config gefunden - erzeuge Default-Config (Star-System-Welt)"
  SN=$(printf '%s' "${SERVER_NAME:-NexusPanel Space Engineers}" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g')
  cat > "$CFG" <<NEXUSCFG
{{file:files/SpaceEngineers-Dedicated.cfg}}
NEXUSCFG
fi
# VRage Remote API: Grundlage fuer Kick/Ban/Spielerliste im Panel.
# Port 8080 wird NICHT auf den Host published — nur das Backend erreicht
# ihn ueber das Docker-Netz. Key wird einmalig generiert und bleibt in
# der cfg (das Panel liest ihn von dort).
grep -q "<RemoteApiEnabled>" "$CFG" || sed -i "s|</MyConfigDedicated>|  <RemoteApiEnabled>true</RemoteApiEnabled>\n</MyConfigDedicated>|" "$CFG"
grep -q "<RemoteSecurityKey>" "$CFG" || sed -i "s|</MyConfigDedicated>|  <RemoteSecurityKey></RemoteSecurityKey>\n</MyConfigDedicated>|" "$CFG"
grep -q "<RemoteApiPort>" "$CFG" || sed -i "s|</MyConfigDedicated>|  <RemoteApiPort>8080</RemoteApiPort>\n</MyConfigDedicated>|" "$CFG"
sed -i "s|<RemoteApiEnabled>[^<]*</RemoteApiEnabled>|<RemoteApiEnabled>true</RemoteApiEnabled>|" "$CFG"
if grep -qE "<RemoteSecurityKey ?/>|<RemoteSecurityKey></RemoteSecurityKey>" "$CFG"; then
  RKEY=$(head -c 16 /dev/urandom | base64)
  sed -i "s|<RemoteSecurityKey />|<RemoteSecurityKey>$RKEY</RemoteSecurityKey>|; s|<RemoteSecurityKey/>|<RemoteSecurityKey>$RKEY</RemoteSecurityKey>|; s|<RemoteSecurityKey></RemoteSecurityKey>|<RemoteSecurityKey>$RKEY</RemoteSecurityKey>|" "$CFG"
  echo "[nexus] Remote-API-Key generiert"
fi
# Spiel-Port: Das Panel gibt den Host-Port in SE_PORT vor (template.yaml:
# match_host_env) und leitet ihn 1:1 in den Container. Der Server muss genau
# diese Nummer als ServerPort tragen, weil er sie selbst bei Steam anmeldet —
# sonst zeigt sein Listeneintrag auf einen anderen SE-Server desselben Rechners.
PORT=$(printf '%s' "${SE_PORT:-27016}" | tr -cd '0-9')
[ -n "$PORT" ] || PORT=27016
sed -i "s|<ServerPort>[^<]*</ServerPort>|<ServerPort>$PORT</ServerPort>|" "$CFG"
echo "[nexus] Spiel-Port: $PORT/udp"
LAST=$(ls -1dt "$INSTANCE_DIR"/Saves/*/Sandbox.sbc 2>/dev/null | head -n 1)
if [ -n "$LAST" ]; then
  WORLD=$(basename "$(dirname "$LAST")")
  echo "[nexus] Lade vorhandenen Save: $WORLD"
  sed -i "s|<LoadWorld.*|<LoadWorld>Z:\\\\appdata\\\\space-engineers\\\\instances\\\\$INST\\\\Saves\\\\$WORLD</LoadWorld>|" "$CFG"
  # Der Dedicated Server ignoriert SessionSettings und Mods der cfg,
  # sobald eine Welt geladen wird — massgeblich ist die Welt-Konfiguration
  # Sandbox_config.sbc (seit SE 1.199; Log: "overriding checkpoint
  # settings"). Aeltere Saves ohne diese Datei nutzen den Checkpoint
  # Sandbox.sbc. Deshalb: bei jedem Start cfg -> Welt-Config syncen.
  # Das Panel schreibt nur die cfg; dieser Sync macht sie wirksam und
  # ueberlebt auch einen Shutdown-Save des Servers.
  TARGET=$(dirname "$LAST")/Sandbox_config.sbc
  [ -f "$TARGET" ] || TARGET=$LAST
  echo "[nexus] Synchronisiere Einstellungen und Mods aus der Config in den Welt-Save ($(basename "$TARGET"))"
  cp "$TARGET" "$TARGET.nexus-bak"
  # Diese Liste muss deckungsgleich mit den "SessionSettings.*"-Eintraegen in
  # backend/app/services/se_config.py sein — ein Feld, das hier fehlt, laesst
  # sich im Panel setzen und bleibt trotzdem wirkungslos, weil der Welt-Save
  # gewinnt. Der Test tests/test_se_templates.py haelt beide Seiten
  # deckungsgleich; Aenderungen brauchen ein Recreate (Script steckt im Container).
  SYNC_TAGS="MaxPlayers GameMode OnlineMode EnvironmentHostility AutoHealing WeaponsEnabled
    CargoShipsEnabled ThrusterDamage EnableCopyPaste EnableSpectator
    AutoSaveInMinutes InventorySizeMultiplier AssemblerSpeedMultiplier
    AssemblerEfficiencyMultiplier RefinerySpeedMultiplier WelderSpeedMultiplier
    GrinderSpeedMultiplier HarvestRatioMultiplier HackSpeedMultiplier
    CharacterSpeedMultiplier BlocksInventorySizeMultiplier SpawnShipTimeMultiplier
    ProceduralDensity PredefinedAsteroids EnableVoxelDestruction StationVoxelSupport
    EnableVoxelHand ViewDistance EnableSpiders EnableWolfs EnableDrones MaxDrones
    EnableEncounters EnablePlanetaryEncounters EnableContainerDrops EnableOxygen
    EnableOxygenPressurization EnableJetpack EnableRadiation PermanentDeath
    EnableRespawnShips SpawnWithTools EnableSurvivalBuffs EnableAutorespawn
    EnableSpaceSuitRespawn BlockLimitsEnabled MaxGridSize MaxBlocksPerPlayer
    TotalPCU MaxFloatingObjects MaxFactionsCount EnableIngameScripts EnableResearch
    EnableSubgridDamage DestructibleBlocks EnableConvertToStation
    EnableSupergridding EnableSunRotation SunRotationIntervalMinutes WeatherSystem
    WeatherLightingDamage EnvironmentDamageMultiplier EnableEconomy
    EnableBountyContracts EnablePcuTrading TradeFactionsCount ReputationDecayRate
    EconomyTickInSeconds TrashRemovalEnabled VoxelTrashRemovalEnabled
    BackpackDespawnTimer PlayerInactivityThreshold RemoveOldIdentitiesH
    MaxBackupSaves EnableFriendlyFire EnableTurretsFriendlyFire EnableTeamBalancing
    InfiniteAmmo SyncDistance PhysicsIterations SimplifiedSimulation
    AdaptiveSimulationQuality EnableSelectivePhysicsUpdates Enable3rdPersonView
    EnableRecoil RealisticSound ShowPlayerNamesOnHud EnableGoodBotHints
    StartInRespawnScreen EnableJumpSignatures AllowDampeningToHostileGrids
    BlueprintShare BlueprintShareTimeout EnableRemoteBlockRemoval
    AdjustableMaxVehicleSpeed ScrapEnabled MaxPlanets DepositsCountCoefficient
    DepositSizeDenominator TotalBotLimit PiratePCU MinDropContainerRespawnTime
    MaxDropContainerRespawnTime NPCGridClaimTimeLimit EncounterDensity
    GlobalEncounterPCU GlobalEncounterCap GlobalEncounterTimer
    GlobalEncounterEnableRemovalTimer GlobalEncounterMinRemovalTimer
    GlobalEncounterMaxRemovalTimer GlobalEncounterRemovalTimeClock
    PlanetaryEncounterTimerFirst PlanetaryEncounterTimerMin
    PlanetaryEncounterTimerMax PlanetaryEncounterDespawnTimeout
    PlanetaryEncounterDesiredSpawnRange PlanetaryEncounterPresenceRange
    PlanetaryEncounterExistingStructuresRange PlanetaryEncounterAreaLockdownRange
    FoodConsumptionRate SolarRadiationIntensity EnableReducedStatsOnRespawn
    RespawnShipDelete OptimalSpawnDistance ResetForageableItems
    ResetForageableItemsTimeM ResetForageableItemsDistance ExperimentalMode
    EnableScripterRole EnableUnsafePistonImpulses EnableUnsafeRotorTorques
    EnableShareInertiaTensor MaxProductionQueueLength
    BroadcastControllerMaxOfflineTransmitDistance GridStorageMaxPerPlayer
    GridStorageQueueLimit GridStorageAllowsInventory GridStorageMaxDistance
    GridStorageCombatCooldown GridStorageRetrievalTimeMinMinutes
    GridStorageRetrievalTimeMaxMinutes GridStorageRetrievalTimeMultiplier
    GridStorageMinutesPerPCU GridStorageMinutesPerKm GridStorageExpediteFactor
    GridStorageExpediteCostPerSecond FloraDensityMultiplier BlockCountThreshold
    PlayerDistanceThreshold OptimalGridCount StopGridsPeriodMin
    PlayerCharacterRemovalThreshold VoxelPlayerDistanceThreshold
    VoxelGridDistanceThreshold VoxelAgeThreshold AFKTimeountMin TemporaryContainers
    MaxCargoBags TrashCleanerCargoBagsMaxLiveTime EnemyTargetIndicatorDistance
    EnableFactionPlayerNames EnableFactionVoiceChat EnableMatchComponent
    PreMatchDuration MatchDuration PostMatchDuration MatchRestartWhenEmptyTime
    EnableTeamScoreCounters CanJoinRunning FamilySharing OffensiveWordsFiltering"
  # Ein Tag, das im Welt-Save fehlt, laesst sich nicht per sed ersetzen — es
  # muss eingefuegt werden. Sonst behaelt der Save den .NET-Feld-Default (bei
  # ProceduralDensity die 0 = keine Asteroiden), egal was in der cfg steht.
  # Der Settings-Block wird einmal extrahiert, damit die Schleife nicht fuer
  # jedes der ~180 Tags den ganzen Save durchsucht.
  SETBLOCK=/tmp/nexus-settings.xml
  MISSING=/tmp/nexus-missing.xml
  sed -n "/<Settings/,/<\/Settings>/p" "$TARGET" > "$SETBLOCK"
  : > "$MISSING"
  for tag in $SYNC_TAGS; do
    VAL=$(grep -m1 -o "<$tag>[^<]*</$tag>" "$CFG")
    [ -n "$VAL" ] || continue
    if grep -q "<$tag>" "$SETBLOCK"; then
      sed -i "/<Settings/,/<\/Settings>/s|<$tag>[^<]*</$tag>|$VAL|" "$TARGET"
    else
      printf '    %s\n' "$VAL" >> "$MISSING"
    fi
  done
  if [ -s "$MISSING" ]; then
    echo "[nexus] Ergaenze $(wc -l < "$MISSING" | tr -d ' ') im Welt-Save fehlende Einstellung(en)"
    awk -v mf="$MISSING" '
      /<Settings/ && !d { print; while ((getline l < mf) > 0) print l; d=1; next }
      { print }
    ' "$TARGET" > "$TARGET.nexus-new" && mv "$TARGET.nexus-new" "$TARGET"
  fi
  rm -f "$SETBLOCK" "$MISSING"
  MODIDS=$(grep -o "<PublishedFileId>[0-9]*</PublishedFileId>" "$CFG" | grep -o "[0-9][0-9]*")
  MODS_TMP=/tmp/nexus-mods.xml
  if [ -n "$MODIDS" ]; then
    {
      echo "  <Mods>"
      for id in $MODIDS; do
        printf '    <ModItem>\n      <Name>%s.sbm</Name>\n      <PublishedFileId>%s</PublishedFileId>\n      <PublishedServiceName>Steam</PublishedServiceName>\n    </ModItem>\n' "$id" "$id"
      done
      echo "  </Mods>"
    } > "$MODS_TMP"
  else
    echo "  <Mods />" > "$MODS_TMP"
  fi
  awk -v mf="$MODS_TMP" '
    /<Mods ?\/>/ && !done { while ((getline l < mf) > 0) print l; done=1; next }
    /<Mods>/ && !done { while ((getline l < mf) > 0) print l; done=1; skip=1; next }
    skip && /<\/Mods>/ { skip=0; next }
    skip { next }
    { print }
  ' "$TARGET" > "$TARGET.nexus-new" && mv "$TARGET.nexus-new" "$TARGET"
  echo "[nexus] Mods im Welt-Save: $(grep -c "<PublishedFileId>" "$TARGET")"
  # Admins: Die cfg-Liste <Administrators> allein reicht seit dem
  # Promote-System nicht — massgeblich ist <PromotedUsers> im Checkpoint
  # (Sandbox.sbc). Deshalb cfg -> Checkpoint syncen (Level "Admin").
  # Block-Extraktion per awk statt sed-Range: <Administrators> steht in der
  # cfg einzeilig, ein sed-Range wuerde bis Dateiende laufen und alle
  # Mod-IDs einsammeln. Zusaetzlich hart auf SteamID64-Laenge (17) filtern.
  ADMINIDS=$(awk '/<Administrators>/{f=1} f{print} /<\/Administrators>/{f=0}' "$CFG" | grep -oE "[0-9]{17}")
  PROM_TMP=/tmp/nexus-promoted.xml
  {
    echo "  <PromotedUsers>"
    if [ -n "$ADMINIDS" ]; then
      echo "    <dictionary>"
      for sid in $ADMINIDS; do
        printf '      <item>\n        <Key>%s</Key>\n        <Value>Admin</Value>\n      </item>\n' "$sid"
      done
      echo "    </dictionary>"
    else
      echo "    <dictionary />"
    fi
    echo "  </PromotedUsers>"
  } > "$PROM_TMP"
  awk -v pf="$PROM_TMP" '
    /<PromotedUsers ?\/>/ && !d { while ((getline l < pf) > 0) print l; d=1; next }
    /<PromotedUsers>/ && !d { while ((getline l < pf) > 0) print l; d=1; s=1; next }
    s && /<\/PromotedUsers>/ { s=0; next }
    s { next }
    /<\/MyObjectBuilder_Checkpoint>/ && !d { while ((getline l < pf) > 0) print l; d=1; print; next }
    { print }
  ' "$LAST" > "$LAST.nexus-new" && mv "$LAST.nexus-new" "$LAST"
  echo "[nexus] Admins im Welt-Save: $(sed -n "/<PromotedUsers>/,/<\/PromotedUsers>/p" "$LAST" | grep -c "<Key>")"
else
  echo "[nexus] Kein Save vorhanden - neue Welt wird aus der Config erzeugt"
  sed -i "s|<LoadWorld.*|<LoadWorld />|" "$CFG"
fi
rm -f "$INSTANCE_DIR"/SpaceEngineersDedicated_*.log

# ── Laufzeit ────────────────────────────────────────────────────────
# Der Container sieht alle CPUs des Hosts, darf aber nur sein Limit nutzen.
# SE legt seine Worker-Threads nach der gemeldeten CPU-Zahl an; bei 20
# gemeldeten und 6 erlaubten Kernen stehen sich die Worker gegenseitig im Weg.
# WINE_CPU_TOPOLOGY meldet die erlaubte Zahl und bindet den Server an genau
# so viele Kerne. Gewaehlt werden die, die in der letzten Sekunde am wenigsten
# zu tun hatten. Ist die Variable schon gesetzt, bleibt sie unangetastet.
pick_cpus() {
  { grep '^cpu[0-9]' /proc/stat; sleep 1; grep '^cpu[0-9]' /proc/stat; } | awk -v n="$1" '
    { id = substr($1, 4) + 0; busy = $2 + $3 + $4 + $7 + $8 + $9
      if (id in first) load[id] = busy - first[id]; else first[id] = busy
      if (id > max) max = id }
    END {
      for (k = 0; k < n; k++) {
        best = -1
        for (id = 0; id <= max; id++)
          if ((id in load) && !(id in taken) && (best < 0 || load[id] < load[best])) best = id
        if (best < 0) break
        taken[best] = 1
      }
      out = ""
      for (id = 0; id <= max; id++) if (id in taken) out = out (out == "" ? "" : ",") id
      print out
    }'
}
if [ -z "${WINE_CPU_TOPOLOGY:-}" ] && read -r QUOTA PERIOD < /sys/fs/cgroup/cpu.max 2>/dev/null && [ "$QUOTA" != max ]; then
  NCPU=$(( (QUOTA + PERIOD - 1) / PERIOD ))
  if [ "$NCPU" -ge 2 ] && [ "$NCPU" -lt "$(nproc)" ]; then
    CPUS=$(pick_cpus "$NCPU")
    # Nur setzen, wenn wirklich NCPU IDs herauskamen (Kommas zaehlen).
    if [ "$(printf '%s' "$CPUS" | tr -cd ',' | wc -c)" -eq $((NCPU - 1)) ]; then
      export WINE_CPU_TOPOLOGY="$NCPU:$CPUS"
    fi
  fi
fi
echo "[nexus] Laufzeit: $(wine --version 2>/dev/null), fsync=${WINEFSYNC:-0}, CPU-Topologie=${WINE_CPU_TOPOLOGY:-unveraendert}"

cd $GAME_DIR/DedicatedServer64
echo "[nexus] Starte Space Engineers Dedicated Server (Instanz: $INST)"
# Kein exec: Die Shell bleibt PID 1 und reicht das Stopp-Signal weiter. Auf
# SIGTERM (docker stop, Panel-Stopp/-Neustart) reagiert der Server nicht — er
# wurde nach 30 s hart beendet, der Stand seit dem letzten Autosave war weg.
# Auf SIGINT (Strg+C) speichert er die Welt und beendet sich selbst.
SE_PID=
trap 'echo "[nexus] Stopp angefordert - Server speichert und beendet sich"; [ -n "$SE_PID" ] && kill -INT "$SE_PID" 2>/dev/null' TERM INT
wine SpaceEngineersDedicated.exe -noconsole -ignorelastsession -path "Z:\\appdata\\space-engineers\\instances\\$INST" &
SE_PID=$!
wait "$SE_PID"
RC=$?
# wait kehrt beim Eintreffen des Signals sofort zurueck — auf das echte Ende warten.
while kill -0 "$SE_PID" 2>/dev/null; do
  wait "$SE_PID"
  RC=$?
done
exit $RC
