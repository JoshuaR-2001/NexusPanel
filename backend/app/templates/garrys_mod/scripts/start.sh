#!/bin/sh
# Startscript fuer das Garry's-Mod-Template.
#
# Laeuft via `/bin/sh -c` als Container-Entrypoint (das Image-Entrypoint
# wird ersetzt, siehe template.yaml -> command_file). Deshalb POSIX sh,
# kein Bash.
#
# Warum ein eigenes Script statt eines fertigen GMod-Images: es gibt kein
# gepflegtes Standard-Image fuer GMod (Stand 2026-07-26). cm2network/steamcmd
# ist dagegen aktiv gepflegt und bringt die 32-Bit-Bibliotheken mit, die
# srcds braucht.
#
# ── SteamCMD laeuft NICHT als root ─────────────────────────────────
# Das Tag :root startet den Container als root (USER ist im Image leer).
# SteamCMD verweigert dann aber jede Installation:
#     ERROR! Failed to install app '4020' (Missing file permissions)
# Die Meldung ist irrefuehrend — das Zielverzeichnis ist sehr wohl
# beschreibbar. Am 2026-07-26 belegt: dieselbe App laeuft als Benutzer
# steam anstandslos durch, als root scheitert selbst die winzige App 1007.
#
# Dieses Script nutzt den Root-Start deshalb nur fuer das, wofuer man ihn
# braucht — Verzeichnisse anlegen und die Besitzrechte der frisch
# angelegten Volumes setzen — und wechselt danach per setpriv auf steam.
# Genau dieses Muster setzt auch das Capability-Profil des Panels voraus
# (CHOWN, SETUID, SETGID sind dafuer da).
#
# ── Reihenfolge der SteamCMD-Parameter ist heikel ──────────────────
# force_install_dir muss VOR login stehen. Das Beispiel im offiziellen
# Facepunch-Wiki hat login zuerst — damit scheitert 4020 reproduzierbar
# mit "Missing configuration". Nicht "aufraeumen".
#
# Erststart laedt rund 6,9 GB (am 2026-07-26 gemessen: 6 870 007 094 Byte).
#
# Die Bundle-Dateien unter files/ werden beim LADEN des Templates woertlich
# in dieses Script hineinkopiert (Platzhalter-Mechanik, siehe Panel-Wiki
# unter "Bundle-Aufbau"). Achtung beim Bearbeiten: die Ersetzung wirkt
# ueberall im Script, auch in Kommentaren — deshalb steht hier nirgends ein
# ausgeschriebenes Beispiel.

set -u

STEAMCMD=/home/steam/steamcmd/steamcmd.sh
GAME_DIR=/home/steam/gmod
CFG_DIR=$GAME_DIR/garrysmod/cfg
STEAM_HOME=/home/steam

# ── Benutzerwechsel ────────────────────────────────────────────────
# Laeuft der Container ausnahmsweise nicht als root (anderes Image-Tag),
# sind wir vermutlich schon steam — dann direkt ausfuehren statt zu
# wechseln, sonst scheitert setpriv mangels Rechten.
STEAM_UID=$(id -u steam 2>/dev/null || echo 1000)
STEAM_GID=$(id -g steam 2>/dev/null || echo 1000)

if [ "$(id -u)" = "0" ]; then
  als_steam() {
    setpriv --reuid="$STEAM_UID" --regid="$STEAM_GID" --init-groups \
      env HOME="$STEAM_HOME" "$@"
  }
else
  als_steam() { env HOME="$STEAM_HOME" "$@"; }
fi

# ── Eingaben normalisieren ─────────────────────────────────────────
# Alles, was in eine Config-Datei oder Kommandozeile wandert, wird hier
# eingegrenzt. Ein Servername mit Anfuehrungszeichen wuerde sonst die
# cfg-Zeile zerlegen.
GAMEMODE=$(printf '%s' "${GAMEMODE:-sandbox}" | tr -cd 'a-z0-9_')
[ -n "$GAMEMODE" ] || GAMEMODE=sandbox

SERVER_NAME=$(printf '%s' "${SERVER_NAME:-NexusPanel Garry's Mod}" | tr -d '"\n\r' | cut -c1-63)
SERVER_PASSWORD=$(printf '%s' "${SERVER_PASSWORD:-}" | tr -d '"\n\r ' | cut -c1-63)
RCON_PASSWORD=$(printf '%s' "${RCON_PASSWORD:-}" | tr -d '"\n\r ' | cut -c1-63)
WORKSHOP_COLLECTION=$(printf '%s' "${WORKSHOP_COLLECTION:-}" | tr -cd '0-9')
STEAM_WEBAPI_KEY=$(printf '%s' "${STEAM_WEBAPI_KEY:-}" | tr -cd 'A-Za-z0-9')
GSLT_TOKEN=$(printf '%s' "${GSLT_TOKEN:-}" | tr -cd 'A-Za-z0-9')
START_MAP=$(printf '%s' "${START_MAP:-}" | tr -cd 'A-Za-z0-9_-')

case "${TICKRATE:-66}" in
  33|66) TICKRATE=${TICKRATE:-66} ;;
  *) echo "[nexus] Tickrate '${TICKRATE:-}' unzulaessig - nutze 66"; TICKRATE=66 ;;
esac

# ── Spielmodus-Weiche ──────────────────────────────────────────────
# NEEDS_WS=1 bedeutet: der Spielmodus ist nicht im Spiel enthalten und
# kommt ausschliesslich aus einer Workshop-Collection.
case "$GAMEMODE" in
  sandbox)    DEFAULT_MAP=gm_construct;       DEFAULT_SLOTS=16; NEEDS_WS=0 ;;
  # Garry's Mod liefert NUR gm_construct und gm_flatgrass mit — keine
  # einzige TTT-Karte. Die frühere Vorgabe `ttt_minecraft_b5` existierte
  # deshalb nie auf der Platte, und srcds drehte beim Startversuch endlos
  # in "Install library folder not found" (Server 54, 2026-07-26).
  #
  # Eine Workshop-Collection rettet das NICHT: `+host_workshop_collection`
  # greift erst, wenn der Server laeuft — die Startkarte muss vorher da
  # sein. Wer auf einer echten TTT-Karte starten will, laedt sie vorab in
  # garrysmod/maps und traegt sie als START_MAP ein.
  terrortown) DEFAULT_MAP=gm_construct;       DEFAULT_SLOTS=24; NEEDS_WS=0 ;;
  darkrp)     DEFAULT_MAP=rp_downtown_v4c_v2; DEFAULT_SLOTS=32; NEEDS_WS=1 ;;
  prop_hunt)  DEFAULT_MAP=ph_indoorpool;      DEFAULT_SLOTS=20; NEEDS_WS=1 ;;
  *)
    echo "[nexus] FEHLER: Unbekannter Spielmodus '$GAMEMODE'."
    echo "[nexus] Erlaubt: sandbox, terrortown, darkrp, prop_hunt"
    exit 1
    ;;
esac

if [ "$NEEDS_WS" = "1" ] && [ -z "$WORKSHOP_COLLECTION" ]; then
  echo "[nexus] FEHLER: Der Spielmodus '$GAMEMODE' ist nicht im Spiel enthalten."
  echo "[nexus] Trage im Assistenten eine Workshop-Collection-ID ein, die den"
  echo "[nexus] Spielmodus mitbringt - sonst startet der Server ohne Spielmodus."
  echo "[nexus] Details: Dokumentation -> Garry's Mod -> Spielmodi"
  exit 1
fi

if [ -n "$WORKSHOP_COLLECTION" ] && [ -z "$STEAM_WEBAPI_KEY" ]; then
  echo "[nexus] WARNUNG: Workshop-Collection gesetzt, aber kein Steam-Web-API-Key."
  echo "[nexus] srcds ignoriert die Collection dann ohne Fehlermeldung."
  echo "[nexus] Key erstellen unter steamcommunity.com/dev/apikey"
fi

MAP=${START_MAP:-}
[ -n "$MAP" ] || MAP=$DEFAULT_MAP

SLOTS=$(printf '%s' "${MAXPLAYERS:-}" | tr -cd '0-9')
[ -n "$SLOTS" ] || SLOTS=$DEFAULT_SLOTS
[ "$SLOTS" -ge 1 ] 2>/dev/null || SLOTS=$DEFAULT_SLOTS
[ "$SLOTS" -le 128 ] 2>/dev/null || SLOTS=128

# ── Installation ───────────────────────────────────────────────────
# Drei Anlaeufe wie bei space_engineers: SteamCMD bricht bei Netzproblemen
# gern mit Exit 0 ab, deshalb wird auf die Binary geprueft, nicht auf den
# Rueckgabewert.
# Docker legt ein frisches Named Volume als root:root an. /home/steam/gmod
# existiert im Image nicht, das Volume gehoert deshalb root — steam koennte
# dort nicht installieren. Einmalig geradeziehen, danach schreibt steam
# selbst und der rekursive Durchlauf entfaellt (bei 6,9 GB spuerbar).
mkdir -p "$GAME_DIR" "$STEAM_HOME/Steam"
if [ "$(stat -c %u "$GAME_DIR")" != "$STEAM_UID" ]; then
  echo "[nexus] Setze Besitzrechte der Server-Daten auf steam (einmalig)"
  chown -R "$STEAM_UID:$STEAM_GID" "$GAME_DIR" "$STEAM_HOME/Steam" || true
fi

echo "[nexus] Installiere/aktualisiere Garry's Mod Dedicated Server (App-ID 4020)"
echo "[nexus] Der Erststart laedt rund 6,9 GB - das dauert."
i=0
while [ $i -lt 3 ]; do
  # force_install_dir VOR login — andere Reihenfolge scheitert, siehe Kopf.
  # validate nur bei der Erstinstallation: Es setzt bei jedem Lauf alle
  # ausgelieferten Dateien zurueck — auch cfg/server.cfg, die danach dem Nutzer
  # gehoert — und kostet jedes Mal Minuten.
  VALIDATE=validate
  [ -x "$GAME_DIR/srcds_run" ] && VALIDATE=
  als_steam "$STEAMCMD" +force_install_dir "$GAME_DIR" +login anonymous \
    +app_update 4020 $VALIDATE +quit || true
  [ -x "$GAME_DIR/srcds_run" ] && break
  i=$((i + 1))
  echo "[nexus] SteamCMD-Versuch $i fehlgeschlagen - erneuter Versuch in 10s"
  sleep 10
done

if [ ! -x "$GAME_DIR/srcds_run" ]; then
  echo "[nexus] FEHLER: Installation via SteamCMD fehlgeschlagen"
  exit 1
fi

# ── Startkarte pruefen ─────────────────────────────────────────────
# Erst hier moeglich: vor der Installation ist maps/ leer.
#
# Ohne diese Pruefung endet eine fehlende Karte nicht in einem Fehler,
# sondern in einer Endlosschleife — srcds versucht sie ueber die
# Workshop-API nachzuladen, scheitert an SteamAPI_Init und wiederholt
# "Install library folder not found" bis jemand den Container stoppt.
# Genau das ist bei Server 54 stundenlang passiert. Fail-fast ist hier
# ungleich freundlicher als ein Server, der scheinbar laeuft.
MAP_DIR=$GAME_DIR/garrysmod/maps
if [ ! -f "$MAP_DIR/$MAP.bsp" ]; then
  echo "[nexus] FEHLER: Die Startkarte '$MAP' ist nicht installiert."
  echo "[nexus] Vorhandene Karten:"
  # Ohne Treffer gibt der Glob sich selbst zurueck — dann lieber nichts.
  for f in "$MAP_DIR"/*.bsp; do
    [ -f "$f" ] || continue
    echo "[nexus]   - $(basename "$f" .bsp)"
  done
  echo "[nexus] Garry's Mod bringt ab Werk nur gm_construct und gm_flatgrass mit."
  echo "[nexus] Workshop-Karten muessen VOR dem Start in garrysmod/maps liegen —"
  echo "[nexus] '+host_workshop_collection' laedt sie erst, wenn der Server laeuft,"
  echo "[nexus] und kann die Startkarte deshalb nicht liefern."
  exit 1
fi

# ── Configs ────────────────────────────────────────────────────────
mkdir -p "$CFG_DIR"

# server.cfg: nur beim ersten Start. Danach gehoert sie dem Nutzer.
#
# Das Spiel liefert selbst eine (praktisch leere) cfg/server.cfg mit. Die
# fruehere Pruefung "Datei fehlt" griff deshalb nie: nexus_managed.cfg wurde
# nie eingebunden, und Servername, Passwort, Platzzahl und RCON-Passwort aus
# dem Panel kamen nicht an (RCON-Verbindungen wurden zurueckgesetzt).
# Massgeblich ist jetzt, ob die Datei die Panel-Zeile enthaelt.
if ! grep -q 'nexus_managed.cfg' "$CFG_DIR/server.cfg" 2>/dev/null; then
  if [ "$(wc -c < "$CFG_DIR/server.cfg" 2>/dev/null || echo 0)" -lt 64 ]; then
    echo "[nexus] Lege server.cfg an"
    cat > "$CFG_DIR/server.cfg" <<'NEXUS_SERVER_CFG'
{{file:files/server.cfg}}
NEXUS_SERVER_CFG
  else
    # Eigene server.cfg des Nutzers: nur die Einbindung ergaenzen.
    echo "[nexus] Ergaenze server.cfg um die Panel-Werte"
    printf '\n// Panel-verwaltete Werte (bei jedem Start neu erzeugt)\nexec nexus_managed.cfg\n' >> "$CFG_DIR/server.cfg"
  fi
fi

# Spielmodus-Config: je Spielmodus eine eigene Datei, ebenfalls nur beim
# ersten Start angelegt. Der Dateiname traegt den Spielmodus, damit ein
# Wechsel per Recreate die alte Datei nicht ueberschreibt.
GM_CFG=$CFG_DIR/nexus_gm_$GAMEMODE.cfg
if [ ! -f "$GM_CFG" ]; then
  echo "[nexus] Lege Config fuer Spielmodus '$GAMEMODE' an"
  case "$GAMEMODE" in
    sandbox)
      cat > "$GM_CFG" <<'NEXUS_GM_CFG'
{{file:files/gamemodes/sandbox.cfg}}
NEXUS_GM_CFG
      ;;
    terrortown)
      cat > "$GM_CFG" <<'NEXUS_GM_CFG'
{{file:files/gamemodes/terrortown.cfg}}
NEXUS_GM_CFG
      ;;
    darkrp)
      cat > "$GM_CFG" <<'NEXUS_GM_CFG'
{{file:files/gamemodes/darkrp.cfg}}
NEXUS_GM_CFG
      ;;
    prop_hunt)
      cat > "$GM_CFG" <<'NEXUS_GM_CFG'
{{file:files/gamemodes/prop_hunt.cfg}}
NEXUS_GM_CFG
      ;;
  esac
fi

# nexus_managed.cfg: bei JEDEM Start neu. Hier stehen die Werte, die das
# Panel verwaltet. server.cfg bindet die Datei als letzte Zeile ein —
# dadurch gewinnen Panel-Einstellungen gegen Handaenderungen in server.cfg.
echo "[nexus] Schreibe nexus_managed.cfg"
{
  echo "// Automatisch erzeugt vom NexusPanel bei jedem Start."
  echo "// Aenderungen hier werden ueberschrieben - nutze server.cfg."
  echo "hostname \"$SERVER_NAME\""
  echo "maxplayers $SLOTS"
  if [ -n "$RCON_PASSWORD" ]; then
    echo "rcon_password \"$RCON_PASSWORD\""
  fi
  echo "sv_password \"$SERVER_PASSWORD\""
  echo "exec nexus_gm_$GAMEMODE.cfg"
} > "$CFG_DIR/nexus_managed.cfg"

# ── Start ──────────────────────────────────────────────────────────
# -norestart: srcds_run startet sonst nach einem Absturz selbst neu und
# der Container merkt nie, dass etwas kaputt ist. Neustarts gehoeren
# Docker bzw. dem Panel.
set -- -game garrysmod -console -norestart \
  -port 27015 \
  -tickrate "$TICKRATE" \
  +maxplayers "$SLOTS" \
  +gamemode "$GAMEMODE" \
  +map "$MAP"

if [ -n "$WORKSHOP_COLLECTION" ]; then
  set -- "$@" +host_workshop_collection "$WORKSHOP_COLLECTION"
fi
if [ -n "$STEAM_WEBAPI_KEY" ]; then
  set -- "$@" -authkey "$STEAM_WEBAPI_KEY"
fi
if [ -n "$GSLT_TOKEN" ]; then
  set -- "$@" +sv_setsteamaccount "$GSLT_TOKEN"
else
  echo "[nexus] Hinweis: kein GSLT-Token gesetzt - der Server erscheint nicht"
  echo "[nexus] im oeffentlichen Serverbrowser. Beitritt nur ueber die IP."
fi

# Die Configs hat root geschrieben — srcds laeuft als steam und muss sie
# auch aendern koennen (z. B. bei ttt_ Einstellungen ueber die Konsole).
chown -R "$STEAM_UID:$STEAM_GID" "$CFG_DIR" 2>/dev/null || true

echo "[nexus] Starte Garry's Mod - Spielmodus '$GAMEMODE', Karte '$MAP', $SLOTS Plaetze"
cd "$GAME_DIR" || exit 1

# exec, damit srcds PID 1 wird und Docker-Signale direkt bekommt — sonst
# kein sauberes Beenden beim Stoppen ueber das Panel.
#
# Hier NICHT die Funktion als_steam verwenden: `exec` ersetzt den Prozess
# durch ein externes Programm und kann keine Shell-Funktion aufloesen
# ("exec: als_steam: not found"). Deshalb beide Faelle ausgeschrieben.
if [ "$(id -u)" = "0" ]; then
  exec setpriv --reuid="$STEAM_UID" --regid="$STEAM_GID" --init-groups \
    env HOME="$STEAM_HOME" ./srcds_run "$@"
else
  exec env HOME="$STEAM_HOME" ./srcds_run "$@"
fi
