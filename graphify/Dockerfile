# graphify-Visualisierungs-Job — regeneriert graphify-out/graph.html (die
# vis-network-Visualisierung fürs Admin-Panel) aus dem bestehenden graph.json.
#
# Reine Re-Render: `graphify cluster-only --no-label` liest NUR graph.json,
# re-clustert deterministisch, wendet die gespeicherten Community-Labels
# wieder an und schreibt graph.html. KEINE Code-Extraktion, kein Merge,
# kein LLM — deshalb frisst dieser Job den rich-Graphen nicht (im Gegensatz
# zu `graphify update`, das gegen den LLM-gebauten Graphen instabil ist und
# Knoten schrittweise weg-prunt). graph.json (Knoten/Kanten/Labels) bleibt
# erhalten; der Host-Skill pflegt es weiter.
# Siehe /ai/docs/tools/nexuspanel.md Abschnitt „graphify-Service".

FROM python:3.13-slim

# Keine Build-Tools nötig: graphifyy und alle tree-sitter-Grammatiken
# liefern Räder für CPython 3.13. setpriv (util-linux) ist im
# Debian-Basisimage bereits enthalten — kein apt, kein gosu.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Version an den Host-Skill gepinnt (0.9.29): Container und Host-Skill
# nutzen denselben Graph-/Label-Format. `cluster-only` lädt nur graph.json
# und die gespeicherten Labels — kein AST-Cache, kein Scan-Root-Abgleich
# nötig, weil hier nie Code extrahiert wird. Sprung auf eine neuere Version:
# Host-Skill parallel aktualisieren, sonst driftet das Format auseinander.
RUN pip install --no-cache-dir 'graphifyy==0.9.29'

# Re-Render-Root. cluster-only ignoriert Code und liest ausschließlich
# $GRAPHIFY_OUT/graph.json, schreibt graph.html + GRAPH_REPORT.md dorthin.
# Der Scan-Root (/home/nexuspanel) ist nur Konvention, kein Cache-Abgleich.
WORKDIR /home/nexuspanel
ENV GRAPHIFY_OUT=/home/nexuspanel/graphify-out

# Entrypoint (entrypoint.sh) ermittelt den Owner von graphify-out und fällt
# per setpriv auf dessen UID/GID zurück — koexistiert mit dem Host-Skill,
# der denselben Graph pflegt. setpriv (util-linux) ist im Basisimage.
COPY entrypoint.sh /entrypoint.sh
COPY cadence.sh /cadence.sh
RUN chmod +x /entrypoint.sh /cadence.sh

ENTRYPOINT ["/entrypoint.sh"]
# Default: alle 30 min graph.html re-rendern. cluster-only liest nur
# graph.json, ist idempotent (~3 s, Knoten/Kanten bleiben erhalten) und
# braucht kein Netz. cadence.sh (unten) überspringt den Lauf, wenn
# graph.html nicht älter als graph.json ist — vermeidet sinnlose Rewrites.
# Manueller Vollrebuild (nur wenn graph.json selbst neu gebaut wurde):
#   docker compose run --rm graphify graphify cluster-only /home/nexuspanel --no-label
CMD ["sh", "/cadence.sh"]