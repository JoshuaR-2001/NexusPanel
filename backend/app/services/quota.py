"""Gemeinsame Kontingent- und Platzierungsprüfung.

Ersetzt die vier Kopien der Org-Limit-Prüfung (Server erstellen/ändern,
Runner erstellen, Org-Transfer) und ergänzt die Multi-Node-Regeln:

1. Org-Limit — Anzahl, CPU, RAM über ALLE Server der Org, egal auf welchem Node.
2. Region — für die Org freigegeben und aktiv.
3. Node — online und mit freier Kapazität (keine Überbuchung; 0 = unbegrenzt).
"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.node import NODE_STATUS_ONLINE, Node, Region
from app.models.organization import Organization
from app.models.server import Server
from app.services import nodes as nodes_service


async def check_org_limits(
    db: AsyncSession,
    org: Organization,
    cpu: int,
    ram_mb: int,
    *,
    exclude_server_id: int | None = None,
    label: str = "der Organisation",
    count_label: str = "",
) -> None:
    """Regel 1: Gesamtkontingent der Org.

    `exclude_server_id` nimmt einen bestehenden Server aus der Summe (Ändern
    seiner Limits bzw. Umzug innerhalb der Org) — er zählt dann auch nicht
    gegen `max_containers`.
    """
    # Summen in der DB statt alle Server-Objekte zu laden
    keep = Server.id != exclude_server_id if exclude_server_id is not None else Server.id.is_not(None)
    total, others, used_cpu, used_ram = (
        await db.execute(
            select(
                func.count(),
                func.count(case((keep, 1))),
                func.coalesce(func.sum(case((keep, Server.cpu_limit), else_=0)), 0),
                func.coalesce(func.sum(case((keep, Server.ram_limit_mb), else_=0)), 0),
            ).where(Server.org_id == org.id)
        )
    ).one()
    is_new = others == total

    if is_new and others >= org.max_containers:
        raise AppError("RESOURCE_LIMIT", f"Container-Limit{count_label} erreicht", 400)
    if int(used_cpu) + cpu > org.max_cpu_cores:
        raise AppError("RESOURCE_LIMIT", f"CPU-Limit {label} überschritten", 400)
    if int(used_ram) + ram_mb > org.max_ram_mb:
        raise AppError("RESOURCE_LIMIT", f"RAM-Limit {label} überschritten", 400)


async def node_usage(db: AsyncSession, node: Node, *, exclude_server_id: int | None = None) -> tuple[int, int]:
    """Zugeteilte (CPU, RAM-MB) aller Server auf dem Node."""
    cond = Server.node_id == node.id
    if node.is_local:
        cond = cond | Server.node_id.is_(None)
    if exclude_server_id is not None:
        cond = cond & (Server.id != exclude_server_id)
    used_cpu, used_ram = (
        await db.execute(
            select(
                func.coalesce(func.sum(Server.cpu_limit), 0), func.coalesce(func.sum(Server.ram_limit_mb), 0)
            ).where(cond)
        )
    ).one()
    # int(): MySQL liefert SUM als Decimal
    return int(used_cpu), int(used_ram)


def _fits(node: Node, used_cpu: int, used_ram: int, cpu: int, ram_mb: int) -> bool:
    if node.max_cpu_cores and used_cpu + cpu > node.max_cpu_cores:
        return False
    if node.max_ram_mb and used_ram + ram_mb > node.max_ram_mb:
        return False
    return True


async def node_has_room(
    db: AsyncSession, node: Node, cpu: int, ram_mb: int, *, exclude_server_id: int | None = None
) -> bool:
    used_cpu, used_ram = await node_usage(db, node, exclude_server_id=exclude_server_id)
    return _fits(node, used_cpu, used_ram, cpu, ram_mb)


async def check_region_allowed(db: AsyncSession, org: Organization, region: Region | None) -> None:
    """Regel 2: Region für die Org freigegeben und aktiv.

    Unbekannte und nicht freigegebene Regionen ergeben dieselbe Meldung ohne
    Namen — sonst ließen sich fremde Regionen per ID durchprobieren.
    """
    if region is None or region.id not in await nodes_service.allowed_region_ids(db, org.id):
        raise AppError("REGION_NOT_ALLOWED", "Diese Region ist für die Organisation nicht freigegeben", 403)
    if not region.enabled:
        raise AppError("REGION_DISABLED", f"Region '{region.name}' ist deaktiviert", 400)


async def pick_node(
    db: AsyncSession,
    region: Region,
    cpu: int,
    ram_mb: int,
    *,
    exclude_server_id: int | None = None,
    exclude_node_id: int | None = None,
) -> Node:
    """Regel 3: in der Region den Online-Node mit dem meisten freien RAM wählen."""
    candidates = (
        await db.execute(
            select(Node).where(Node.region_id == region.id, Node.status == NODE_STATUS_ONLINE)
        )
    ).scalars().all()
    candidates = [n for n in candidates if n.id != exclude_node_id]
    if not candidates:
        raise AppError("NODE_OFFLINE", f"In Region '{region.name}' ist kein Node erreichbar", 503)

    best: tuple[float, Node] | None = None
    for node in candidates:
        used_cpu, used_ram = await node_usage(db, node, exclude_server_id=exclude_server_id)
        if not _fits(node, used_cpu, used_ram, cpu, ram_mb):
            continue
        free = float("inf") if not node.max_ram_mb else node.max_ram_mb - used_ram
        if best is None or free > best[0]:
            best = (free, node)
    if best is None:
        raise AppError("NODE_CAPACITY", f"Region '{region.name}' hat keine freie Kapazität", 400)
    return best[1]


async def resolve_region(db: AsyncSession, region_id: int | None) -> Region | None:
    """Gewählte Region laden; ohne Angabe die Standard-Region."""
    if region_id is None:
        region = await nodes_service.get_default_region(db)
        if region is None:
            await nodes_service.ensure_local_node(db)
            region = await nodes_service.get_default_region(db)
        return region
    return (await db.execute(select(Region).where(Region.id == region_id))).scalar_one_or_none()


async def check_placement(
    db: AsyncSession,
    org: Organization,
    cpu: int,
    ram_mb: int,
    *,
    region_id: int | None = None,
    exclude_server_id: int | None = None,
    exclude_node_id: int | None = None,
    skip_org_limits: bool = False,
) -> Node:
    """Alle drei Regeln prüfen und den Ziel-Node liefern (neuer Server/Umzug)."""
    if not skip_org_limits:
        await check_org_limits(db, org, cpu, ram_mb, exclude_server_id=exclude_server_id)
    region = await resolve_region(db, region_id)
    await check_region_allowed(db, org, region)
    return await pick_node(
        db, region, cpu, ram_mb, exclude_server_id=exclude_server_id, exclude_node_id=exclude_node_id
    )


async def check_resize(db: AsyncSession, org: Organization, server: Server, new_cpu: int, new_ram_mb: int) -> None:
    """Limits eines bestehenden Servers erhöhen: Org-Limit + Kapazität seines Nodes."""
    if new_cpu <= server.cpu_limit and new_ram_mb <= server.ram_limit_mb:
        return
    await check_org_limits(db, org, new_cpu, new_ram_mb, exclude_server_id=server.id)
    node = await nodes_service.node_for_server(db, server)
    if not await node_has_room(db, node, new_cpu, new_ram_mb, exclude_server_id=server.id):
        raise AppError("NODE_CAPACITY", "Der Node dieses Servers hat dafür keine freie Kapazität", 400)
