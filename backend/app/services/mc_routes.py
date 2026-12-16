"""Minecraft-Adressen für Server auf entfernten Nodes.

Der mc-router des Masters kennt nur Container am eigenen Docker. Die
Server-Adressen (`sv-….<domain>`) zeigen per DNS aber auf den Master — ein
Server auf einem Slave wäre darüber nicht erreichbar. Deshalb trägt das Panel
im mc-router des Masters je solchem Server eine Weiterleitung auf den
mc-router des Slaves ein (`<public_host>:25565`). Der reicht anhand desselben
Hostnamens an den richtigen Container durch.

Folge: Jede Adresse funktioniert ohne DNS-Änderung, der Spielverkehr läuft
dann aber über den Master. Wer das nicht will, lässt die Domain direkt auf den
Slave zeigen — dann greift die Weiterleitung schlicht nicht.

Die Routen leben im Speicher des mc-routers; sie werden bei jedem Heartbeat
abgeglichen und überstehen so auch dessen Neustart.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.models.base import get_async_session_factory
from app.models.node import NODE_STATUS_DISABLED, Node
from app.models.server import Server
from app.services.templates import get_effective_template

logger = logging.getLogger(__name__)

SLAVE_ROUTER_PORT = 25565

# Was dieses Panel zuletzt selbst eingetragen hat: {Adresse: Ziel}. Nur diese
# Einträge werden je wieder entfernt — lokale Routen (die der mc-router selbst
# aus Docker-Labels bildet) fasst der Abgleich nie an.
_managed: dict[str, str] = {}


async def desired_routes(db) -> dict[str, str]:
    """{Server-Adresse: 'slave-host:25565'} für tcp-geroutete Server auf Slaves."""
    nodes = {
        n.id: n
        for n in (await db.execute(select(Node).where(Node.is_local.is_(False)))).scalars().all()
        if n.public_host and n.status != NODE_STATUS_DISABLED
    }
    if not nodes:
        return {}
    servers = (
        await db.execute(
            select(Server).where(Server.node_id.in_(list(nodes)), Server.domain.is_not(None))
        )
    ).scalars().all()
    routes: dict[str, str] = {}
    routing_cache: dict[tuple[str, int], str] = {}
    for server in servers:
        key = (server.template_name, server.org_id)
        if key not in routing_cache:
            template = await get_effective_template(db, server.template_name, server.org_id)
            routing_cache[key] = str((template or {}).get("routing") or "tcp")
        if routing_cache[key] != "tcp":
            continue
        routes[server.domain.lower()] = f"{nodes[server.node_id].public_host}:{SLAVE_ROUTER_PORT}"
    return routes


def local_container_endpoints() -> dict[str, tuple[str, set[str]]]:
    """{Container-ID: (Name, IPs)} aller laufenden lokalen Container — eine Docker-Abfrage."""
    from app.services.docker import docker_client

    result: dict[str, tuple[str, set[str]]] = {}
    with docker_client() as client:
        for entry in client.api.containers():
            name = (entry.get("Names") or ["/"])[0].lstrip("/")
            networks = ((entry.get("NetworkSettings") or {}).get("Networks") or {}).values()
            ips = {str(n.get("IPAddress")) for n in networks if n.get("IPAddress")}
            result[entry["Id"]] = (name, ips)
    return result


async def local_fallback_routes(db, current: dict) -> dict[str, str]:
    """Lokale, laufende Server, deren Route fehlt oder woandershin zeigt → {Adresse: 'container:port'}.

    Eigentlich bildet der mc-router lokale Routen selbst aus den Docker-Labels.
    Er gibt diese Überwachung aber nach einem einzigen Verbindungsfehler zum
    Docker-Proxy für immer auf — neue und neu erstellte Server blieben dann
    unerreichbar, bis jemand den mc-router neu startet. Als Netz darunter trägt
    das Panel fehlende Adressen selbst ein (Ziel: Container-Name, der im
    gemeinsamen Docker-Netz auflösbar ist und einen IP-Wechsel übersteht).

    Zeigt eine Route weder auf den Namen noch auf eine IP des eigenen Containers,
    hat sie jemand über die mc-router-API umgeleitet — sie wird zurückgesetzt.
    """
    import asyncio

    from app.services.docker import docker_url

    servers = [
        s for s in (
            await db.execute(
                select(Server).where(
                    Server.status.in_(("running", "starting")), Server.domain.is_not(None), Server.container_id.is_not(None)
                )
            )
        ).scalars().all()
        if docker_url(s.node_id) is None
    ]
    if not servers:
        return {}
    try:
        endpoints = await asyncio.to_thread(local_container_endpoints)
    except Exception:
        return {}  # Docker gerade nicht erreichbar — nichts eintragen, nichts umschreiben
    routes: dict[str, str] = {}
    for server in servers:
        address = server.domain.lower()
        template = await get_effective_template(db, server.template_name, server.org_id)
        if str((template or {}).get("routing") or "tcp") != "tcp":
            continue
        port = int((template or {}).get("default_port") or 25565)
        found = endpoints.get(server.container_id) or next(
            (v for cid, v in endpoints.items() if cid.startswith(server.container_id)), None
        )
        if not found:
            continue
        name, ips = found
        expected = {f"{name}:{port}", *(f"{ip}:{port}" for ip in ips)}
        if (current.get(address) or {}).get("backend") in expected:
            continue
        if address in current:
            logger.warning("mc-router-Route %s zeigt auf %s statt auf den eigenen Container — zurückgesetzt",
                           address, current[address].get("backend"))
        routes[address] = f"{name}:{port}"
    return routes


async def sync_routes() -> int:
    """Soll und Ist im mc-router des Masters abgleichen. Liefert die Zahl der Änderungen."""
    base = settings.mc_router_api_url.rstrip("/")
    if not base:
        return 0
    changes = 0
    try:
        headers = {"X-API-KEY": settings.mc_router_api_key} if settings.mc_router_api_key else {}
        async with httpx.AsyncClient(timeout=5, headers=headers) as client:
            current = (await client.get(f"{base}/routes")).json() or {}
            factory = get_async_session_factory()
            async with factory() as db:
                wanted = await desired_routes(db)
                missing_local = await local_fallback_routes(db, current)
            for address, backend in missing_local.items():
                if address not in current:
                    logger.warning(
                        "mc-router kennt den lokalen Server %s nicht — Route vom Panel eingetragen "
                        "(Docker-Überwachung des mc-routers prüfen/neu starten)", address,
                    )
                resp = await client.post(f"{base}/routes", json={"serverAddress": address, "backend": backend})
                resp.raise_for_status()
                changes += 1
            for address, backend in wanted.items():
                if (current.get(address) or {}).get("backend") != backend:
                    resp = await client.post(f"{base}/routes", json={"serverAddress": address, "backend": backend})
                    resp.raise_for_status()
                    changes += 1
                _managed[address] = backend
            for address in [a for a in _managed if a not in wanted]:
                # Nur entfernen, wenn dort noch UNSER Ziel steht — ist der Server
                # inzwischen lokal, hat der mc-router die Route selbst übernommen.
                if (current.get(address) or {}).get("backend") == _managed[address]:
                    await client.delete(f"{base}/routes/{address}")
                    changes += 1
                _managed.pop(address, None)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("mc-router-Routen konnten nicht abgeglichen werden: %s", exc.__class__.__name__)
    return changes
