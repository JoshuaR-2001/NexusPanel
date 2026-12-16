#!/bin/sh
# graphify-Visualisierungs-Job — Render-Cadence (kopiebasiert).
#
# Regeneriert graphify-out/graph.html (die vis-network-Visualisierung fürs
# Admin-Panel), OHNE die shared graph.json oder die LLM-Community-Labels
# anzufassen. `graphify cluster-only` re-clustert deterministisch, ändert
# aber Community-Zuordnungen und remappt Labels auf Hub-Knoten — bei
# wiederholten Läufen würde das die LLM-Labels schrittweise degradieren
# (219 → 220 Communities, Hub-Namen statt LLM-Namen). Um das zu vermeiden,
# läuft cluster-only auf einer KOPPIE von graph.json + Labels in /tmp; nur
# die resultierende graph.html (und GRAPH_REPORT.md) fließen zurück in den
# shared graphify-out-Bind. graph.json und .graphify_labels.json bleiben
# byte-identisch (Owner-Skill / AI-Queries unbeeinträchtigt).
#
# Auslöser: graph.html fehlt ODER ist älter als graph.json (der Host-Skill
# hat den Graph neu gebaut → Visualisierung veraltet). Sonst überspringen.
# graph.json fehlt → warten, bis der Host-Skill gebaut hat (frischer Clone).

set -eu

ROOT="${1:-/home/nexuspanel}"
OUT="${GRAPHIFY_OUT:-/home/nexuspanel/graphify-out}"
GJSON="$OUT/graph.json"
GHTML="$OUT/graph.html"
LABELS="$OUT/.graphify_labels.json"
INTERVAL=1800  # 30 min
WORK="/tmp/graphify-render"

render() {
  # Saubere temporäre Arbeitsumgebung. cluster-only schreibt graph.html,
  # GRAPH_REPORT.md und ein eigenes Backup (2026-MM-DD/) ausschließlich
  # hierher — der shared Bind wird nur gelesen.
  rm -rf "$WORK"
  mkdir -p "$WORK"
  cp "$GJSON" "$WORK/graph.json"
  # Labels mitkopieren, damit cluster-only die Community-Namen wiederverwenden
  # kann. Fehlen sie, läuft cluster-only mit Community-N-Platzhaltern.
  [ -f "$LABELS" ] && cp "$LABELS" "$WORK/.graphify_labels.json" || true

  # --no-label: kein LLM-Aufruf. --graph zeigt auf die Kopie, damit
  # cluster-only ausschließlich in $WORK liest/schreibt. GRAPHIFY_OUT=$WORK
  # hält auch Backups/Analyse-Dateien im Temp-Verzeichnis.
  GRAPHIFY_OUT="$WORK" graphify cluster-only "$ROOT" --no-label \
      --graph "$WORK/graph.json" || {
    echo "[cadence] cluster-only fehlgeschlagen — erneut im nächsten Zyklus."
    return 0
  }

  # Nur die Visualisierung (und Report) zurückkopieren. graph.json und
  # .graphify_labels.json bewusst NICHT — sie bleiben beim Host-Stand.
  [ -f "$WORK/graph.html" ] && cp "$WORK/graph.html" "$GHTML"
  [ -f "$WORK/GRAPH_REPORT.md" ] && cp "$WORK/GRAPH_REPORT.md" "$OUT/GRAPH_REPORT.md" || true
  rm -rf "$WORK"
  echo "[cadence] graph.html regeneriert."
}

while true; do
  if [ ! -f "$GJSON" ]; then
    echo "[cadence] graph.json fehlt — warte auf Host-Skill-Build."
  elif [ ! -f "$GHTML" ]; then
    echo "[cadence] graph.html fehlt — erstmaliger Render."
    render
  elif [ "$GJSON" -nt "$GHTML" ]; then
    echo "[cadence] graph.json neuer als graph.html — re-render."
    render
  else
    echo "[cadence] graph.html aktuell — überspringe."
  fi
  sleep "$INTERVAL"
done