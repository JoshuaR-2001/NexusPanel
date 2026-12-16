"""WireGuard-Verwaltung für entfernte Nodes.

Das Backend hat selbst keine Netzwerkrechte. Es erzeugt Schlüssel und
Adressen, schreibt die `<name>.conf` für den Slave und meldet dem `wg`-Dienst
(eigener Container mit NET_ADMIN) den gewünschten Peer-Stand. Die Meldung ist
**deklarativ**: immer die vollständige Liste — der Dienst gleicht ab. So heilt
jeder Aufruf (und jeder Backend-Start) einen verlorenen Zustand von selbst.

Der private Schlüssel eines Slaves existiert nur in der einmal ausgelieferten
`.conf`; gespeichert wird ausschließlich der öffentliche.
"""

from __future__ import annotations

import base64
import ipaddress
import logging

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.models.node import NODE_STATUS_DISABLED, Node

logger = logging.getLogger(__name__)

MAX_NODE_ID = 254  # Docker-Subnetz 10.78.<id>.0/24 und Port 20000+id


def generate_keypair() -> tuple[str, str]:
    """(privat, öffentlich) im WireGuard-Format (Base64 der 32 Rohbytes)."""
    private = X25519PrivateKey.generate()
    priv_raw = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    pub_raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def _subnet() -> ipaddress.IPv4Network:
    return ipaddress.IPv4Network(settings.wg_subnet)


def master_wg_ip() -> str:
    """Der Master hat immer die erste Adresse des WG-Netzes."""
    return str(next(_subnet().hosts()))


def node_docker_subnet(node_id: int) -> str:
    """Spiele-Netz eines Slaves — je Node eindeutig, über WG zum Master geroutet."""
    if not 1 <= node_id <= MAX_NODE_ID:
        raise AppError("NODE_LIMIT", f"Node-ID {node_id} außerhalb 1–{MAX_NODE_ID}", 400)
    return settings.wg_node_subnet_template.format(id=node_id)


async def next_free_ip(db: AsyncSession) -> str:
    used = set((await db.execute(select(Node.wg_ip).where(Node.wg_ip.is_not(None)))).scalars().all())
    used.add(master_wg_ip())
    for host in _subnet().hosts():
        if str(host) not in used:
            return str(host)
    raise AppError("WG_SUBNET_FULL", "Im WireGuard-Netz ist keine Adresse mehr frei", 400)


def is_configured() -> bool:
    return bool(settings.wg_api_secret and settings.wg_endpoint)


def require_configured() -> None:
    if not is_configured():
        raise AppError(
            "WG_NOT_CONFIGURED",
            "WireGuard ist am Master nicht eingerichtet (WG_ENDPOINT und WG_API_SECRET in der .env "
            "setzen und den Dienst 'wg' starten).",
            400,
        )


def _api_url(path: str) -> str:
    return f"http://{settings.wg_proxy_host}:{settings.wg_api_port}{path}"


async def _api(method: str, path: str, json: dict | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.request(
                method, _api_url(path), json=json, headers={"X-Nexus-Secret": settings.wg_api_secret}
            )
    except httpx.HTTPError as exc:
        raise AppError("WG_UNREACHABLE", f"WireGuard-Dienst nicht erreichbar: {exc.__class__.__name__}", 503)
    if resp.status_code >= 400:
        raise AppError("WG_ERROR", f"WireGuard-Dienst meldet Fehler {resp.status_code}", 502)
    return resp.json()


async def master_public_key() -> str:
    require_configured()
    info = await _api("GET", "/status")
    key = info.get("public_key")
    if not key:
        raise AppError("WG_ERROR", "WireGuard-Dienst liefert keinen öffentlichen Schlüssel", 502)
    return key


async def peer_status() -> dict[str, dict]:
    """{öffentlicher Schlüssel: {latest_handshake, rx, tx}} — leer, wenn WG nicht eingerichtet."""
    if not is_configured():
        return {}
    try:
        return (await _api("GET", "/status")).get("peers") or {}
    except AppError:
        return {}


def desired_peers(nodes: list[Node]) -> list[dict]:
    peers = []
    for node in nodes:
        if node.is_local or not node.wg_ip or not node.wg_public_key:
            continue
        if node.status == NODE_STATUS_DISABLED:
            continue  # abgeschalteter Node: Peer raus, Tunnel zu
        peers.append(
            {
                "node_id": node.id,
                "public_key": node.wg_public_key,
                "wg_ip": node.wg_ip,
                "docker_subnet": node_docker_subnet(node.id),
                "docker_port": node.docker_port,
                "forward_port": settings.wg_docker_port_base + node.id,
            }
        )
    return peers


async def sync_peers(db: AsyncSession, *, strict: bool = True) -> None:
    """Vollständigen Soll-Stand an den wg-Dienst melden."""
    if not is_configured():
        if strict:
            require_configured()
        return
    nodes = list((await db.execute(select(Node))).scalars().all())
    try:
        await _api("PUT", "/peers", {"peers": desired_peers(nodes)})
    except AppError:
        if strict:
            raise
        logger.warning("WireGuard-Peers konnten nicht abgeglichen werden (Dienst nicht erreichbar)")


def build_conf(node: Node, private_key: str, master_pubkey: str) -> str:
    """Inhalt der `<name>.conf`: gültige wg-quick-Datei + Nexus-Angaben als Kommentare."""
    return (
        f"# NexusPanel Slave-Konfiguration — GEHEIM. Wer diese Datei hat, ist dieser Node.\n"
        f"# Nexus-Node-Id = {node.id}\n"
        f"# Nexus-Node-Name = {node.name}\n"
        f"# Nexus-Master-WG = {master_wg_ip()}\n"
        f"# Nexus-Docker-Port = {node.docker_port}\n"
        f"# Nexus-Docker-Subnet = {node_docker_subnet(node.id)}\n"
        f"# Nexus-Network = {settings.traefik_network}\n"
        f"\n"
        f"[Interface]\n"
        f"PrivateKey = {private_key}\n"
        f"Address = {node.wg_ip}/32\n"
        f"\n"
        f"[Peer]\n"
        f"PublicKey = {master_pubkey}\n"
        f"Endpoint = {settings.wg_endpoint}\n"
        f"AllowedIPs = {master_wg_ip()}/32\n"
        f"PersistentKeepalive = 25\n"
    )
