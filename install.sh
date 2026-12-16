#!/usr/bin/env bash
# NexusPanel — Ersteinrichtung. Fragt zuerst: Master oder Slave?
#
#   Master: Panel, Datenbank, Abrechnung. Hier verwaltet man alles.
#   Slave:  nur Rechenleistung. Hängt per WireGuard am Master, hat kein
#           eigenes Webpanel. Braucht die <name>.conf aus dem Master
#           (Admin → Regionen & Nodes → Node anlegen).
#
# Aufruf:  sudo ./install.sh                      (fragt nach)
#          sudo ./install.sh master
#          sudo ./install.sh slave /pfad/zu/<name>.conf
#          sudo ./install.sh images               (nur die Spiel-Images bauen)
#
# Spiel-Images, die in keiner Registry liegen (images/*/Dockerfile, z. B. Space
# Engineers), werden auf jedem Node lokal gebaut — bei master und slave
# automatisch, mit NEXUS_SKIP_IMAGES=1 nicht. Nach einem Update mit neuem
# Image-Tag: ./install.sh images auf jedem Node.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SLAVE_DIR="${NEXUS_SLAVE_DIR:-/opt/nexus-slave}"
[[ "$SLAVE_DIR" =~ ^/[A-Za-z0-9/_.-]+$ ]] || { echo "FEHLER: NEXUS_SLAVE_DIR enthält unerwartete Zeichen." >&2; exit 1; }
WG_NAME="nexus"

die()  { echo "FEHLER: $*" >&2; exit 1; }
info() { echo "==> $*"; }
need() { command -v "$1" >/dev/null 2>&1 || die "'$1' fehlt. $2"; }

# Wert einer '# Nexus-Xyz = wert'-Zeile aus der .conf lesen.
conf_value() {
  sed -n "s/^# Nexus-$2 = \(.*\)$/\1/p" "$1" | head -n1 | tr -d '\r'
}

# Lokale Spiel-Images bauen. Tag aus der Zeile '# nexus-image: <tag>' im Dockerfile.
# Schon vorhandene Tags werden übersprungen (NEXUS_REBUILD_IMAGES=1 erzwingt den Bau).
build_images() {
  need docker "Docker installieren: https://docs.docker.com/engine/install/"
  local dir tag found=0
  for dir in "$HERE"/images/*/; do
    [[ -f "$dir/Dockerfile" ]] || continue
    tag="$(sed -n 's/^# nexus-image: \([a-z0-9][a-z0-9._\/-]*:[A-Za-z0-9._-]*\)$/\1/p' "$dir/Dockerfile" | head -n1)"
    [[ -n "$tag" ]] || die "In $dir/Dockerfile fehlt die Zeile '# nexus-image: <name>:<tag>'."
    found=1
    if [[ -z "${NEXUS_REBUILD_IMAGES:-}" ]] && docker image inspect "$tag" >/dev/null 2>&1; then
      info "Image $tag ist vorhanden."
      continue
    fi
    info "Baue $tag (lädt mehrere GB, dauert einige Minuten) ..."
    docker build -t "$tag" "$dir" || die "Bau von $tag fehlgeschlagen."
  done
  [[ $found -eq 1 ]] || info "Keine Spiel-Images gefunden ($HERE/images fehlt) — übersprungen."
}

# Beim Einrichten mitbauen; ein Fehlschlag (z. B. kein Netz) hält die Einrichtung nicht auf.
build_images_optional() {
  if [[ -n "${NEXUS_SKIP_IMAGES:-}" ]]; then
    info "Spiel-Images übersprungen (NEXUS_SKIP_IMAGES). Nachholen: ./install.sh images"
    return 0
  fi
  ( build_images ) || echo "WARNUNG: Spiel-Images nicht gebaut — Templates mit lokalem Image (Space Engineers) starten erst nach './install.sh images'." >&2
}

install_master() {
  need docker "Docker installieren: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || die "Docker-Compose-Plugin fehlt."
  cd "$HERE"
  if [[ ! -f .env ]]; then
    cp .env.example .env
    chmod 600 .env
    info ".env aus .env.example angelegt — bitte ausfüllen (siehe docs/DEPLOYMENT.md) und erneut starten."
    exit 0
  fi
  # Platzhalter aus .env.example dürfen nie in Betrieb gehen: SECRET_KEY würde
  # sonst unbemerkt als öffentlich bekannter JWT-Schlüssel akzeptiert.
  if grep -Eq '^(SECRET_KEY|ENCRYPTION_KEY|DB_PASSWORD)=(<|changeme$|$)' .env; then
    die ".env enthält noch Platzhalter (SECRET_KEY, ENCRYPTION_KEY oder DB_PASSWORD) — erst ausfüllen, siehe docs/DEPLOYMENT.md."
  fi
  # Das Panel hängt am Traefik-Netz; Compose bricht sonst mit "network not found" ab.
  docker network inspect proxy_network >/dev/null 2>&1 || {
    info "Docker-Netz proxy_network fehlt — lege es an (Traefik muss daran hängen, siehe docs/DEPLOYMENT.md)."
    docker network create proxy_network >/dev/null
  }
  # Bind-Mounts des Backends (läuft als UID 1008). Von Docker angelegt gehörten
  # sie root: Das Backend stürzte schon beim Anlegen seines Log-Ordners ab.
  local backup_dir
  backup_dir="$(sed -n 's/^BACKUP_HOST_PATH=\(.*\)$/\1/p' .env | head -n1)"
  for dir in "${backup_dir:-/home/backups}" /ai/logs/nexuspanel; do
    [[ -d "$dir" ]] || install -d -o 1008 -g 1008 "$dir" 2>/dev/null \
      || echo "WARNUNG: $dir ließ sich nicht anlegen — als root anlegen und UID 1008 geben." >&2
  done
  local profile=()
  if grep -Eq '^WG_ENDPOINT=.+' .env && grep -Eq '^WG_API_SECRET=.{24,}' .env; then
    profile=(--profile multinode)
    info "Multi-Node ist eingerichtet — der WireGuard-Dienst wird mitgestartet."
  else
    info "Multi-Node ist nicht eingerichtet (WG_ENDPOINT/WG_API_SECRET leer) — Start als Ein-Host-Panel."
  fi
  docker compose "${profile[@]}" up -d --build
  build_images_optional
  info "Master läuft. Slaves legst du im Panel unter Admin → Regionen & Nodes an."
}

install_slave() {
  local conf="${1:-}"
  [[ $EUID -eq 0 ]] || die "Die Slave-Einrichtung braucht root (WireGuard, Firewall)."
  if [[ -z "$conf" ]]; then
    read -r -p "Pfad zur <name>.conf aus dem Master: " conf
  fi
  [[ -f "$conf" ]] || die "Datei nicht gefunden: $conf"

  need docker "Docker installieren: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || die "Docker-Compose-Plugin fehlt."
  need wg-quick "WireGuard installieren, z. B.: apt install wireguard-tools"
  need iptables "iptables installieren, z. B.: apt install iptables"

  local node_name master_wg docker_port docker_subnet network wg_ip
  node_name="$(conf_value "$conf" Node-Name)"
  master_wg="$(conf_value "$conf" Master-WG)"
  docker_port="$(conf_value "$conf" Docker-Port)"
  docker_subnet="$(conf_value "$conf" Docker-Subnet)"
  network="$(conf_value "$conf" Network)"
  wg_ip="$(sed -n 's/^Address = \([0-9.]*\)\/32$/\1/p' "$conf" | head -n1)"

  # Die Werte landen in Firewall-Regeln und Dateien — nur klar geformte annehmen.
  local ip_re='^[0-9]{1,3}(\.[0-9]{1,3}){3}$'
  [[ "$node_name" =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || die "Node-Name in der .conf fehlt oder ist ungültig."
  [[ "$master_wg" =~ $ip_re ]] || die "Master-Adresse in der .conf fehlt oder ist ungültig."
  [[ "$wg_ip" =~ $ip_re ]] || die "Eigene WG-Adresse in der .conf fehlt oder ist ungültig."
  [[ "$docker_port" =~ ^[0-9]{2,5}$ ]] || die "Docker-Port in der .conf fehlt oder ist ungültig."
  [[ "$docker_subnet" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ ]] || die "Docker-Subnetz in der .conf fehlt oder ist ungültig."
  [[ "$network" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$ ]] || die "Netzwerkname in der .conf fehlt oder ist ungültig."

  info "Richte Slave '$node_name' ein (WG $wg_ip, Master $master_wg, Spiele-Netz $docker_subnet)."

  # 1) Spiele-Netz mit dem vom Master vergebenen Subnetz
  if docker network inspect "$network" >/dev/null 2>&1; then
    local have
    have="$(docker network inspect "$network" -f '{{(index .IPAM.Config 0).Subnet}}')"
    [[ "$have" == "$docker_subnet" ]] || die "Docker-Netz '$network' existiert mit anderem Subnetz ($have statt $docker_subnet)."
    if ! docker network inspect "$network" -f '{{json .Options}}' | grep -q "trusted_host_interfaces\":\"$WG_NAME\""; then
      echo "WARNUNG: Docker-Netz '$network' wurde ohne Tunnel-Freigabe angelegt — die Konsole (RCON) vom" >&2
      echo "         Master aus funktioniert so nicht. Netz ohne Container neu anlegen lassen (docker network rm)." >&2
    fi
  else
    # trusted_host_interfaces (Docker >= 28): nur die Tunnel-Schnittstelle darf
    # Container-Adressen direkt ansprechen — sonst verwirft Docker das schon vor
    # der Firewall. Was davon durchkommt, regelt NEXUS-FWD unten.
    docker network create --subnet "$docker_subnet" \
      -o "com.docker.network.bridge.trusted_host_interfaces=$WG_NAME" "$network" >/dev/null
  fi

  # 2) Compose-Dateien
  install -d -m 700 "$SLAVE_DIR"
  install -m 600 "$HERE/slave/docker-compose.yml" "$SLAVE_DIR/docker-compose.yml"
  umask 077
  cat > "$SLAVE_DIR/.env" <<ENV
NEXUS_WG_IP=$wg_ip
NEXUS_DOCKER_PORT=$docker_port
NEXUS_NETWORK=$network
ENV

  # 3) WireGuard-Konfiguration + Firewall, die mit dem Tunnel kommt und geht.
  #
  # Veröffentlichte Docker-Ports werden VOR der INPUT-Kette umgeschrieben (DNAT)
  # und laufen durch FORWARD — eine INPUT-Regel allein schützt die Docker-API
  # also nicht. Deshalb eine eigene Kette NEXUS-FWD, eingehängt in DOCKER-USER:
  #   1. Master -> Docker-API (erkannt an der ursprünglichen Zieladresse): erlaubt
  #   2. jeder andere Verbindungsaufbau zur Docker-API (Spielserver auf diesem
  #      Rechner, Nachbarn im selben Netzsegment): verworfen
  #   3. Master -> Spiele-Netz (Konsole/RCON): erlaubt
  #   4. alles andere, das über den Tunnel hereinkommt: verworfen
  #   5. Container dürfen von sich aus nichts in den Tunnel schicken
  # Zusätzlich INPUT für den Fall, dass Docker den Port im Userspace bedient.
  install -d -m 700 /etc/wireguard
  local target="/etc/wireguard/$WG_NAME.conf"
  local api="-p tcp -m conntrack --ctorigdst $wg_ip --ctorigdstport $docker_port"
  awk -v m="$master_wg" -v p="$docker_port" -v s="$docker_subnet" -v d="$SLAVE_DIR" -v w="$wg_ip" -v api="$api" '
    # Nur bekannte Zeilen übernehmen — die Datei wird von wg-quick als root
    # ausgeführt, fremde PostUp-Zeilen o. Ä. haben darin nichts zu suchen.
    /^#/ || /^[[:space:]]*$/ || /^\[(Interface|Peer)\]$/ { print }
    /^(PrivateKey|Address|PublicKey|Endpoint|AllowedIPs|PersistentKeepalive) = [A-Za-z0-9+\/=.:,_-]+$/ { print }
    /^\[Interface\]$/ {
      print "PostUp = iptables -N NEXUS-FWD 2>/dev/null || iptables -F NEXUS-FWD"
      print "PostUp = iptables -A NEXUS-FWD -i %i -s " m " " api " -j ACCEPT"
      print "PostUp = iptables -A NEXUS-FWD " api " --ctdir ORIGINAL -j DROP"
      print "PostUp = iptables -A NEXUS-FWD -i %i -s " m " -d " s " -j ACCEPT"
      print "PostUp = iptables -A NEXUS-FWD -i %i -j DROP"
      print "PostUp = iptables -A NEXUS-FWD -o %i -m conntrack --ctstate NEW -j DROP"
      print "PostUp = iptables -C DOCKER-USER -j NEXUS-FWD 2>/dev/null || iptables -I DOCKER-USER 1 -j NEXUS-FWD"
      # -C vor -I: Bricht ein späteres PostUp ab, läuft PostDown nicht — ohne die
      # Prüfung hängte jeder Neustartversuch (alle 15 s) zwei weitere Regeln an.
      print "PostUp = iptables -C INPUT -p tcp -d " w " --dport " p " ! -i %i -j DROP 2>/dev/null || iptables -I INPUT -p tcp -d " w " --dport " p " ! -i %i -j DROP"
      print "PostUp = iptables -C INPUT -i %i -p tcp --dport " p " ! -s " m " -j DROP 2>/dev/null || iptables -I INPUT -i %i -p tcp --dport " p " ! -s " m " -j DROP"
      # --force-recreate: Beim Booten startet Docker den Socket-Proxy, bevor es die
      # Tunnel-Adresse gibt; der Port lässt sich nicht binden, und ein bloßes
      # "up -d" startet den Container danach ohne Netz. Neu anlegen bindet sauber.
      # "|| true": Scheitert ein Container (z. B. Port 25565 belegt), bleibt der
      # Tunnel trotzdem stehen — sonst entfernte wg-quick das Interface wieder.
      print "PostUp = docker compose --project-directory " d " up -d --force-recreate || true"
      print "PostDown = iptables -D INPUT -p tcp -d " w " --dport " p " ! -i %i -j DROP || true"
      print "PostDown = iptables -D INPUT -i %i -p tcp --dport " p " ! -s " m " -j DROP || true"
      print "PostDown = iptables -D DOCKER-USER -j NEXUS-FWD || true"
      print "PostDown = iptables -F NEXUS-FWD || true"
      print "PostDown = iptables -X NEXUS-FWD || true"
    }' "$conf" > "$target"
  chmod 600 "$target"
  grep -q '^PrivateKey = ' "$target" && grep -q '^PublicKey = ' "$target" && grep -q '^Endpoint = ' "$target" \
    || die "Die .conf ist unvollständig (PrivateKey/PublicKey/Endpoint fehlen oder haben unerwartete Zeichen)."

  # Der Tunnel braucht Dockers Firewall-Ketten (DOCKER-USER) — also erst nach Docker starten.
  install -d -m 755 "/etc/systemd/system/wg-quick@$WG_NAME.service.d"
  cat > "/etc/systemd/system/wg-quick@$WG_NAME.service.d/nexus.conf" <<UNIT
[Unit]
After=docker.service
Requires=docker.service

[Service]
Restart=on-failure
RestartSec=15
UNIT
  systemctl daemon-reload
  # Requires= stoppt den Tunnel mit Docker — gestartet wird er danach nur wieder,
  # wenn Docker ihn auch will (sonst bliebe der Node nach "systemctl stop docker;
  # systemctl start docker" bis zum Reboot offline).
  systemctl add-wants docker.service "wg-quick@$WG_NAME.service" >/dev/null 2>&1 || true

  # 4) Tunnel starten (und bei jedem Boot)
  systemctl enable "wg-quick@$WG_NAME" >/dev/null 2>&1 || true
  if systemctl is-active --quiet "wg-quick@$WG_NAME"; then
    systemctl restart "wg-quick@$WG_NAME"
  else
    systemctl start "wg-quick@$WG_NAME"
  fi

  build_images_optional

  info "Fertig. Dieser Rechner hat kein eigenes Panel — er erscheint im Master unter"
  info "Admin → Regionen & Nodes als '$node_name' und wird dort nach spätestens 30 s 'online'."
  info "Die Datei $conf enthält den privaten Schlüssel: jetzt löschen oder sicher verwahren."
  info "Prüfen: wg show $WG_NAME   (latest handshake sollte erscheinen)"
}

role="${1:-}"
if [[ -z "$role" ]]; then
  echo "NexusPanel — Ersteinrichtung"
  echo "  1) Master  (Panel, Datenbank, Verwaltung)"
  echo "  2) Slave   (nur Rechenleistung, per WireGuard am Master)"
  read -r -p "Was soll dieser Rechner sein? [1/2]: " answer
  case "$answer" in
    1|master|Master) role=master ;;
    2|slave|Slave)   role=slave ;;
    *) die "Bitte 1 oder 2 wählen." ;;
  esac
fi

case "$role" in
  master) install_master ;;
  slave)  install_slave "${2:-}" ;;
  images) build_images ;;
  *) die "Unbekannte Rolle '$role' (master|slave|images)." ;;
esac
