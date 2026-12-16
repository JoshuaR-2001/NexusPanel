#!/bin/sh
# graphify-Visualisierungs-Job — Entrypoint.
#
# Der Container startet als root, nur um (nötigenfalls) den graphify-out-
# Bind für den richtigen Host-User beschreibbar zu machen, und fällt dann
# auf genau den UID/GID zurück, der graphify-out bereits gehört. So
# koexistiert der Container (re-rendert graph.html) mit dem Host-Skill,
# der denselben Graph pflegt, ohne dass die Besitzrechte auseinanderlaufen.
#
# Fall „Produktion": graphify-out existiert und gehört dem Host-User
#   (z. B. UID 1009) — chown ist ein No-Op, setpriv fällt auf diesen
#   User zurück, graphify schreibt graph.html konsistent.
# Fall „frischer Clone": Docker legt den fehlenden Bind als root an.
#   Owner ist 0 — dann wird nicht gewechselt; graphify läuft als root
#   (cap_drop:ALL + network_mode:none eingegrenzt) und erzeugt root-
#   eigentümliche Dateien, die das Backend ro trotzdem lesen kann. In
#   diesem Fork-Kontext ist kein Host-Skill-Betrieb erwartet.

set -e

OWNER_UID=$(stat -c %u "${GRAPHIFY_OUT:-/home/nexuspanel/graphify-out}" 2>/dev/null || echo 0)
OWNER_GID=$(stat -c %g "${GRAPHIFY_OUT:-/home/nexuspanel/graphify-out}" 2>/dev/null || echo 0)

if [ "$OWNER_UID" != 0 ] && [ "$OWNER_UID" != "$(id -u)" ]; then
  # Besitz konsistent halten (root darf das; braucht CAP_CHOWN). Bei
  # bereits passendem Owner ein No-Op.
  chown -R "$OWNER_UID:$OWNER_GID" "${GRAPHIFY_OUT:-/home/nexuspanel/graphify-out}" 2>/dev/null || true
  # Privilegien abwerfen. setpriv nutzt die bestehenden Root-Caps für
  # setresuid; --clear-groups entfernt supplementary Groups. Danach läuft
  # der graphify-Prozess als Host-User ohne jegliche Capabilities.
  exec setpriv --reuid="$OWNER_UID" --regid="$OWNER_GID" --clear-groups -- "$@"
fi

# Owner ist root (frischer Clone) oder schon der laufende User — direkt
# ausführen.
exec "$@"