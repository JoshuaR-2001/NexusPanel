#!/bin/sh
# Startscript fuer das Valheim-Template.
#
# Laeuft via `/bin/sh -c` als Container-Entrypoint. Deshalb POSIX sh.
#
# Warum ueberhaupt ein Script, obwohl lloesche/valheim-server ein gutes
# Image ist: Valheim stellt seine Weltmodifikatoren ausschliesslich ueber
# Startparameter ein (-preset, -modifier, -setkey). Das Image reicht die
# nur ueber EINE Variable durch (SERVER_ARGS) — im Panel waere das ein
# einzelnes Freitextfeld, in das der Kunde fehlerfreie Kommandozeilen
# tippen muesste.
#
# Dieses Script baut SERVER_ARGS aus einzelnen, validierten Feldern
# zusammen und uebergibt danach an das Original-Bootstrap des Images.
# Alles, was das Image sonst leistet (SteamCMD, Supervisor, Auto-Update,
# Backups, BepInEx), bleibt unveraendert — wir haengen uns nur davor.
#
# Das Image hat KEIN eigenes ENTRYPOINT, nur CMD ["/usr/local/sbin/bootstrap"].
# build_container_config ersetzt beides, deshalb ruft dieses Script das
# Bootstrap ausdruecklich selbst auf. `exec` erhaelt dabei PID 1, damit
# Docker-Signale wie SIGTERM weiterhin ankommen (sonst kein sauberes
# Speichern beim Stoppen).

set -u

BOOTSTRAP=/usr/local/sbin/bootstrap
ARGS=""

# ── Hilfsfunktionen ────────────────────────────────────────────────
# Werte werden gegen eine Positivliste geprueft, nicht nur bereinigt.
# Ein ungueltiger Wert wird verworfen und gemeldet, statt still zu einer
# kaputten Kommandozeile zu werden.

pruefe() {
  # $1 = Anzeigename, $2 = Wert, $3 = erlaubte Werte
  wert=$(printf '%s' "$2" | tr 'A-Z' 'a-z' | tr -cd 'a-z')
  [ -z "$wert" ] && return 1
  [ "$wert" = "standard" ] && return 1
  for erlaubt in $3; do
    [ "$wert" = "$erlaubt" ] && { printf '%s' "$wert"; return 0; }
  done
  echo "[nexus] WARNUNG: '$2' ist kein gueltiger Wert fuer $1 - wird ignoriert" >&2
  return 1
}

modifier() {
  # $1 = Modifikatorname, $2 = Wert, $3 = erlaubte Werte
  if geprueft=$(pruefe "$1" "$2" "$3"); then
    ARGS="$ARGS -modifier $1 $geprueft"
  fi
}

setkey() {
  # $1 = Schaltername, $2 = Wert. Nur ein wahres Ja schaltet ein.
  case "$(printf '%s' "$2" | tr 'A-Z' 'a-z')" in
    true|1|yes|ja|on) ARGS="$ARGS -setkey $1" ;;
  esac
}

# ── Preset zuerst ──────────────────────────────────────────────────
# Die Reihenfolge ist nicht kosmetisch: Valheim wertet die Parameter der
# Reihe nach aus. Stuende das Preset hinter den Modifikatoren, wuerde es
# sie wieder plattmachen.
if preset=$(pruefe preset "${VALHEIM_PRESET:-standard}" \
    "normal casual easy hard hardcore immersive hammer"); then
  ARGS="$ARGS -preset $preset"
fi

# ── Einzelne Modifikatoren ─────────────────────────────────────────
modifier combat       "${MODIFIER_COMBAT:-standard}"       "veryeasy easy hard veryhard"
modifier deathpenalty "${MODIFIER_DEATHPENALTY:-standard}" "casual veryeasy easy hard hardcore"
modifier resources    "${MODIFIER_RESOURCES:-standard}"    "muchless less more muchmore most"
modifier raids        "${MODIFIER_RAIDS:-standard}"        "none muchless less more muchmore"
modifier portals      "${MODIFIER_PORTALS:-standard}"      "casual hard veryhard"

# ── Weltregeln (Schalter) ──────────────────────────────────────────
setkey nobuildcost  "${SETKEY_NOBUILDCOST:-false}"
setkey playerevents "${SETKEY_PLAYEREVENTS:-false}"
setkey passivemobs  "${SETKEY_PASSIVEMOBS:-false}"
setkey nomap        "${SETKEY_NOMAP:-false}"

# ── Freitext-Zusatz ────────────────────────────────────────────────
# Fuer alles, was hier (noch) kein eigenes Feld hat. Bewusst eng
# gefiltert: der Wert landet in einer Umgebungsvariablen, die das
# Bootstrap des Images an die Kommandozeile weiterreicht. Shell-
# Metazeichen haben darin nichts verloren.
if [ -n "${EXTRA_SERVER_ARGS:-}" ]; then
  bereinigt=$(printf '%s' "$EXTRA_SERVER_ARGS" | tr -cd 'A-Za-z0-9 _.:=+-')
  if [ "$bereinigt" != "$EXTRA_SERVER_ARGS" ]; then
    echo "[nexus] WARNUNG: Zeichen aus den Zusatzparametern entfernt" >&2
    echo "[nexus] Erlaubt sind Buchstaben, Ziffern, Leerzeichen und _.:=+-" >&2
  fi
  [ -n "$bereinigt" ] && ARGS="$ARGS $bereinigt"
fi

# ── Ports ──────────────────────────────────────────────────────────
# Das Panel gibt beide Host-Ports vor (template.yaml: match_host_env). Valheim
# nimmt fuer die Steam-Abfrage immer Spielport+1 - eine andere Nummer laesst
# sich nicht einstellen.
SPIELPORT=$(printf '%s' "${SERVER_PORT:-2456}" | tr -cd '0-9')
if [ -n "${NEXUS_QUERY_PORT:-}" ] && [ -n "$SPIELPORT" ] && [ "$NEXUS_QUERY_PORT" != "$((SPIELPORT + 1))" ]; then
  echo "[nexus] WARNUNG: Spielport $SPIELPORT, veroeffentlichter Query-Port $NEXUS_QUERY_PORT." >&2
  echo "[nexus] Valheim beantwortet Steam-Abfragen nur auf $((SPIELPORT + 1)) - der Server" >&2
  echo "[nexus] erscheint deshalb nicht im Serverbrowser." >&2
fi

# ── Uebergabe ans Image ────────────────────────────────────────────
SERVER_ARGS=$(printf '%s' "$ARGS" | sed 's/^[[:space:]]*//')
export SERVER_ARGS

if [ -n "$SERVER_ARGS" ]; then
  echo "[nexus] Weltmodifikatoren aktiv: $SERVER_ARGS"
else
  echo "[nexus] Keine Weltmodifikatoren gesetzt - Valheim-Standardwerte"
fi

if [ ! -x "$BOOTSTRAP" ]; then
  echo "[nexus] FEHLER: $BOOTSTRAP nicht gefunden oder nicht ausfuehrbar." >&2
  echo "[nexus] Das Image hat sein Startverfahren geaendert - Template pruefen." >&2
  exit 1
fi

echo "[nexus] Uebergebe an das Image-Bootstrap"
exec "$BOOTSTRAP"
