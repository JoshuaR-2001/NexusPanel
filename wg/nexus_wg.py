#!/usr/bin/env python3
"""NexusPanel WireGuard-Dienst (läuft nur am Master, eigener Container mit NET_ADMIN).

Aufgaben — bewusst klein gehalten, nur Standardbibliothek:

1. WireGuard-Interface `wg0` halten (Schlüssel in /data, Peers laut Backend).
2. Verwaltungs-API fürs Backend:  GET /status  ·  PUT /peers  (Header X-Nexus-Secret)
3. Docker-Weiterleitungen: lauscht je Node auf `forward_port` und reicht an
   `<wg_ip>:<docker_port>` durch — so braucht das Backend keine Netzwerkrechte.
4. SOCKS5 (nur CONNECT, nur IPv4, nur Ziele in Node-Netzen) für RCON.

Sicherheit: Vom Tunnel her kommt nichts herein (iptables: auf wg0 nur Antworten
auf eigene Verbindungen). Ein übernommener Slave erreicht damit weder API noch
SOCKS noch die Weiterleitungen. Alle Eingaben werden streng geprüft, Befehle
laufen ohne Shell.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import ipaddress
import json
import logging
import os
import struct
import subprocess
from pathlib import Path

log = logging.getLogger("nexus-wg")

IFACE = "wg0"
DATA_DIR = Path(os.environ.get("WG_DATA_DIR", "/data"))
SUBNET = ipaddress.IPv4Network(os.environ.get("WG_SUBNET", "10.77.0.0/24"))
LISTEN_PORT = int(os.environ.get("WG_PORT", "51820"))
API_PORT = int(os.environ.get("WG_API_PORT", "8080"))
SOCKS_PORT = int(os.environ.get("WG_SOCKS_PORT", "1080"))
SECRET = os.environ.get("WG_API_SECRET", "")
FORWARD_PORT_RANGE = (20001, 20254)
MAX_BODY = 256 * 1024


class Invalid(ValueError):
    pass


RFC1918 = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_CONNECTIONS = 256          # gleichzeitige Weiterleitungen/SOCKS-Verbindungen
IDLE_TIMEOUT = 6 * 3600        # Sekunden ohne Daten (tote Leitungen erkennt schon TCP-Keepalive)
_slots = asyncio.Semaphore(MAX_CONNECTIONS)
_local_networks: list[ipaddress.IPv4Network] | None = None


def local_networks() -> list[ipaddress.IPv4Network]:
    """Netze, an denen dieser Container selbst hängt (ohne wg0).

    Ein Node-Netz, das sich damit überschneidet, würde Verkehr des internen
    Panel-Netzes in den Tunnel ziehen — wird deshalb abgelehnt.
    """
    global _local_networks
    if _local_networks is None:
        nets = []
        try:
            out = subprocess.run(("ip", "-4", "-o", "addr", "show"), capture_output=True, text=True).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[1] not in (IFACE, "lo"):
                    nets.append(ipaddress.IPv4Interface(parts[3]).network)
        except Exception:
            nets = []
        _local_networks = nets
    return _local_networks


# ── Prüfung der Eingaben ────────────────────────────────────────────


def master_ip() -> ipaddress.IPv4Address:
    return next(SUBNET.hosts())


def validate_peer(raw: dict) -> dict:
    """Einen Peer aus dem Backend prüfen und normalisieren. Wirft `Invalid`."""
    if not isinstance(raw, dict):
        raise Invalid("Peer ist kein Objekt")
    try:
        key = str(raw["public_key"])
        if len(base64.b64decode(key, validate=True)) != 32:
            raise Invalid("public_key hat nicht 32 Byte")
        wg_ip = ipaddress.IPv4Address(str(raw["wg_ip"]))
        docker_subnet = ipaddress.IPv4Network(str(raw["docker_subnet"]))
        docker_port = int(raw["docker_port"])
        forward_port = int(raw["forward_port"])
        node_id = int(raw["node_id"])
    except Invalid:
        raise
    except Exception as exc:
        raise Invalid(f"Peer unvollständig oder fehlerhaft: {exc.__class__.__name__}") from exc

    if wg_ip not in SUBNET or wg_ip == master_ip():
        raise Invalid("wg_ip liegt nicht im WG-Netz oder ist die des Masters")
    if (
        docker_subnet.prefixlen < 24
        or not any(docker_subnet.subnet_of(net) for net in RFC1918)
        or docker_subnet.overlaps(SUBNET)
        or any(docker_subnet.overlaps(net) for net in local_networks())
    ):
        raise Invalid("docker_subnet: nur RFC-1918-Netze ab /24, nicht das WG-Netz, kein lokal genutztes Netz")
    if not 1 <= docker_port <= 65535:
        raise Invalid("docker_port ungültig")
    if not FORWARD_PORT_RANGE[0] <= forward_port <= FORWARD_PORT_RANGE[1]:
        raise Invalid("forward_port außerhalb des erlaubten Bereichs")
    return {
        "node_id": node_id,
        "public_key": key,
        "wg_ip": str(wg_ip),
        "docker_subnet": str(docker_subnet),
        "docker_port": docker_port,
        "forward_port": forward_port,
    }


def validate_peers(raw: object) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > 254:
        raise Invalid("peers muss eine Liste (max. 254) sein")
    peers = [validate_peer(p) for p in raw]
    for field in ("public_key", "wg_ip", "forward_port", "docker_subnet", "node_id"):
        values = [p[field] for p in peers]
        if len(set(values)) != len(values):
            raise Invalid(f"{field} doppelt vergeben")
    nets = [ipaddress.IPv4Network(p["docker_subnet"]) for p in peers]
    for i, a in enumerate(nets):
        if any(a.overlaps(b) for b in nets[i + 1:]):
            raise Invalid("docker_subnet überschneidet sich")
    return peers


def socks_target_allowed(peers: list[dict], host: str, port: int) -> bool:
    """SOCKS darf nur zu Containern in den Spiele-Netzen der Nodes.

    Bewusst NICHT zur WG-Adresse eines Nodes: dort liegt dessen Docker-API,
    und die soll nur über die eigens dafür eingerichtete Weiterleitung gehen.
    """
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    if not 1 <= port <= 65535 or addr == master_ip():
        return False
    return any(addr in ipaddress.IPv4Network(peer["docker_subnet"]) for peer in peers)


# ── System ──────────────────────────────────────────────────────────


def run(*cmd: str, input_text: str | None = None, check: bool = True) -> str:
    proc = subprocess.run(cmd, input=input_text, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} fehlgeschlagen: {proc.stderr.strip()}")
    return proc.stdout


def private_key_path() -> Path:
    return DATA_DIR / "privatekey"


def setup_interface() -> str:
    """wg0 anlegen/konfigurieren. Liefert den öffentlichen Schlüssel des Masters."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_file = private_key_path()
    if not key_file.exists():
        key = run("wg", "genkey").strip()
        key_file.touch(mode=0o600)
        key_file.write_text(key + "\n")
        log.info("Neuer Master-Schlüssel erzeugt")
    os.chmod(key_file, 0o600)
    public_key = run("wg", "pubkey", input_text=key_file.read_text()).strip()

    run("ip", "link", "del", IFACE, check=False)
    run("ip", "link", "add", IFACE, "type", "wireguard")
    run("wg", "set", IFACE, "listen-port", str(LISTEN_PORT), "private-key", str(key_file))
    run("ip", "address", "add", f"{master_ip()}/{SUBNET.prefixlen}", "dev", IFACE)
    run("ip", "link", "set", IFACE, "up")

    # Vom Tunnel kommt nichts Neues herein — nur Antworten auf eigene Verbindungen.
    for rule in (
        ("-i", IFACE, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"),
        ("-i", IFACE, "-j", "DROP"),
    ):
        if subprocess.run(("iptables", "-C", "INPUT", *rule), capture_output=True).returncode != 0:
            run("iptables", "-A", "INPUT", *rule)
    # Der Dienst leitet nie zwischen Netzen weiter (kein Routing Slave↔Slave/Panel).
    if subprocess.run(("iptables", "-C", "FORWARD", "-j", "DROP"), capture_output=True).returncode != 0:
        run("iptables", "-P", "FORWARD", "DROP")
    return public_key


def apply_wireguard(peers: list[dict]) -> None:
    wanted = {p["public_key"]: p for p in peers}
    current = [line.split("\t")[0] for line in run("wg", "show", IFACE, "peers").splitlines() if line.strip()]
    for key in current:
        if key not in wanted:
            run("wg", "set", IFACE, "peer", key, "remove")
    # Routen der Docker-Netze neu setzen (alte, nicht mehr gewünschte entfernen)
    wanted_routes = {p["docker_subnet"] for p in peers}
    for line in run("ip", "-4", "route", "show", "dev", IFACE).splitlines():
        dest = line.split()[0] if line.split() else ""
        if "/" in dest and dest != str(SUBNET) and dest not in wanted_routes:
            run("ip", "route", "del", dest, "dev", IFACE, check=False)
    for peer in peers:
        run("wg", "set", IFACE, "peer", peer["public_key"],
            "allowed-ips", f"{peer['wg_ip']}/32,{peer['docker_subnet']}")
        run("ip", "route", "replace", peer["docker_subnet"], "dev", IFACE)


def wg_status(public_key: str) -> dict:
    peers: dict[str, dict] = {}
    for line in run("wg", "show", IFACE, "dump", check=False).splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 7:
            handshake = int(parts[4] or 0)
            peers[parts[0]] = {
                "endpoint": parts[2] if parts[2] != "(none)" else None,
                "latest_handshake": handshake or None,
                "rx": int(parts[5] or 0),
                "tx": int(parts[6] or 0),
            }
    return {"public_key": public_key, "listen_port": LISTEN_PORT, "peers": peers}


# ── Weiterleitungen und SOCKS ───────────────────────────────────────


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, alive: list[float] | None = None) -> None:
    """Eine Richtung durchreichen. `alive[0]` ist die letzte Aktivität BEIDER Richtungen:
    Ereignisstrom, Log-Follow und Konsole senden nur in eine Richtung — mit einem
    Timeout je Richtung riss jede Dauerverbindung nach 6 h ab, obwohl Daten flossen."""
    loop = asyncio.get_running_loop()
    alive = alive if alive is not None else [loop.time()]
    try:
        while True:
            try:
                data = await asyncio.wait_for(reader.read(65536), timeout=IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                if loop.time() - alive[0] < IDLE_TIMEOUT:
                    continue
                break
            if not data:
                break
            alive[0] = loop.time()
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


def _keepalive(writer: asyncio.StreamWriter) -> None:
    """TCP-Keepalive zum Slave: Fällt der Rechner aus oder startet neu, endet die
    Verbindung nach rund einer Minute — sonst hinge z. B. der Docker-Ereignisstrom
    des Backends für immer an einer toten Leitung."""
    import socket

    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 30)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 10)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
    except OSError:
        pass


async def _relay(client_r, client_w, host: str, port: int, greeting: bytes | None = None) -> None:
    if _slots.locked():
        client_w.close()   # voll — lieber ablehnen als den Dienst lahmlegen lassen
        return
    async with _slots:
        try:
            up_r, up_w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=8)
        except (OSError, asyncio.TimeoutError):
            client_w.close()
            return
        _keepalive(up_w)
        if greeting is not None:
            client_w.write(greeting)
        alive = [asyncio.get_running_loop().time()]
        await asyncio.gather(_pipe(client_r, up_w, alive), _pipe(up_r, client_w, alive))


class State:
    def __init__(self, public_key: str) -> None:
        self.public_key = public_key
        self.peers: list[dict] = []
        self.forwards: dict[int, tuple[asyncio.AbstractServer, str, int]] = {}
        self.lock = asyncio.Lock()

    def peers_file(self) -> Path:
        return DATA_DIR / "peers.json"

    async def apply(self, peers: list[dict], *, persist: bool = True) -> None:
        async with self.lock:
            await asyncio.to_thread(apply_wireguard, peers)
            self.peers = peers
            wanted = {p["forward_port"]: (p["wg_ip"], p["docker_port"]) for p in peers}
            for port in [p for p, (_, h, dp) in self.forwards.items() if wanted.get(p) != (h, dp)]:
                server, _, _ = self.forwards.pop(port)
                server.close()
            for port, (host, docker_port) in wanted.items():
                if port in self.forwards:
                    continue

                async def handle(r, w, host=host, docker_port=docker_port):
                    await _relay(r, w, host, docker_port)

                server = await asyncio.start_server(handle, "0.0.0.0", port)
                self.forwards[port] = (server, host, docker_port)
            if persist:
                tmp = self.peers_file().with_suffix(".tmp")
                tmp.write_text(json.dumps(peers))
                os.replace(tmp, self.peers_file())
            log.info("Peers abgeglichen: %d", len(peers))


async def handle_socks(state: State, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readexactly(2), timeout=10)
        if head[0] != 5:
            return writer.close()
        methods = await asyncio.wait_for(reader.readexactly(head[1]), timeout=10)
        if 0 not in methods:
            writer.write(b"\x05\xff")
            return writer.close()
        writer.write(b"\x05\x00")
        req = await asyncio.wait_for(reader.readexactly(4), timeout=10)
        if req[1] != 1 or req[3] != 1:  # nur CONNECT, nur IPv4
            writer.write(b"\x05\x07\x00\x01" + b"\x00" * 6)
            return writer.close()
        raw = await asyncio.wait_for(reader.readexactly(6), timeout=10)
        host = str(ipaddress.IPv4Address(raw[:4]))
        port = struct.unpack(">H", raw[4:])[0]
        if not socks_target_allowed(state.peers, host, port):
            log.warning("SOCKS: Ziel %s:%s abgelehnt", host, port)
            writer.write(b"\x05\x02\x00\x01" + b"\x00" * 6)
            return writer.close()
        await _relay(reader, writer, host, port, greeting=b"\x05\x00\x00\x01" + b"\x00" * 6)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
        writer.close()


# ── Verwaltungs-API ─────────────────────────────────────────────────


async def api_response(state: State, method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, dict]:
    if not SECRET or not hmac.compare_digest(headers.get("x-nexus-secret", ""), SECRET):
        return 401, {"error": "unauthorized"}
    if method == "GET" and path == "/status":
        return 200, await asyncio.to_thread(wg_status, state.public_key)
    if method == "PUT" and path == "/peers":
        try:
            peers = validate_peers(json.loads(body or b"{}").get("peers"))
        except (Invalid, json.JSONDecodeError, AttributeError) as exc:
            return 400, {"error": str(exc)}
        try:
            await state.apply(peers)
        except Exception:
            log.exception("Peers konnten nicht angewendet werden")
            return 500, {"error": "apply failed"}
        return 200, {"ok": True, "peers": len(peers)}
    return 404, {"error": "not found"}


async def handle_api(state: State, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        request_line = (await asyncio.wait_for(reader.readline(), timeout=10)).decode("latin-1").split()
        if len(request_line) < 2:
            return writer.close()
        headers: dict[str, str] = {}
        while (line := (await asyncio.wait_for(reader.readline(), timeout=10)).decode("latin-1").strip()):
            if len(headers) >= 64:
                return writer.close()
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or 0)
        if length > MAX_BODY:
            status, payload = 413, {"error": "too large"}
        else:
            body = await asyncio.wait_for(reader.readexactly(length), timeout=10) if length else b""
            status, payload = await api_response(state, request_line[0].upper(), request_line[1], headers, body)
        data = json.dumps(payload).encode()
        writer.write(
            f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data
        )
        await writer.drain()
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ValueError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if len(SECRET) < 24:
        raise SystemExit("WG_API_SECRET fehlt oder ist zu kurz (mind. 24 Zeichen)")
    state = State(setup_interface())
    try:
        saved = validate_peers(json.loads(state.peers_file().read_text()))
        await state.apply(saved, persist=False)
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("Gespeicherte Peers unbrauchbar — warte auf das Backend")

    api = await asyncio.start_server(lambda r, w: handle_api(state, r, w), "0.0.0.0", API_PORT)
    socks = await asyncio.start_server(lambda r, w: handle_socks(state, r, w), "0.0.0.0", SOCKS_PORT)
    log.info("Bereit: WG :%d/udp, API :%d, SOCKS :%d, Master %s", LISTEN_PORT, API_PORT, SOCKS_PORT, master_ip())
    async with api, socks:
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
