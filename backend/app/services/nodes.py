"""Regionen/Nodes: Grundbestand und Auflösung.

`ensure_local_node` ist idempotent und läuft bei jedem Start: Es legt die
Standard-Region und den lokalen Node an, hängt Bestandsserver (node_id NULL)
an den lokalen Node und gibt Orgs ohne jede Freigabe die Standard-Region.
"""

from __future__ import annotations

import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.backup import Backup
from app.models.node import NODE_STATUS_ONLINE, Node, OrgRegion, Region
from app.models.organization import Organization
from app.models.server import Server

logger = logging.getLogger(__name__)

DEFAULT_REGION_SLUG = "standard"
LOCAL_NODE_NAME = "master"


async def get_default_region(db: AsyncSession) -> Region | None:
    return (
        await db.execute(select(Region).where(Region.is_default.is_(True)).order_by(Region.id))
    ).scalars().first()


async def get_local_node(db: AsyncSession) -> Node | None:
    return (
        await db.execute(select(Node).where(Node.is_local.is_(True)).order_by(Node.id))
    ).scalars().first()


async def ensure_local_node(db: AsyncSession) -> Node:
    """Standard-Region + lokalen Node sicherstellen, Bestand nachtragen."""
    region = await get_default_region(db)
    if region is None:
        region = (
            await db.execute(select(Region).where(Region.slug == DEFAULT_REGION_SLUG))
        ).scalar_one_or_none()
        if region is None:
            region = Region(slug=DEFAULT_REGION_SLUG, name="Standard", is_default=True, enabled=True)
            db.add(region)
        else:
            region.is_default = True
        await db.flush()

    node = await get_local_node(db)
    created_local = node is None
    if node is None:
        node = Node(
            region_id=region.id,
            name=LOCAL_NODE_NAME,
            is_local=True,
            status=NODE_STATUS_ONLINE,
        )
        db.add(node)
        await db.flush()
        logger.info("Lokaler Node angelegt (id=%s, Region %s)", node.id, region.slug)

    # Bestand: Server/Backups ohne Node gehören dem lokalen Node.
    await db.execute(update(Server).where(Server.node_id.is_(None)).values(node_id=node.id))
    await db.execute(update(Backup).where(Backup.node_id.is_(None)).values(node_id=node.id))

    # Bestands-Orgs bekommen die Standard-Region — genau einmal, nämlich in dem
    # Lauf, der den lokalen Node anlegt (Update auf Multi-Node). Später nie
    # wieder: sonst bekäme eine Org, der der Super-Admin alles entzogen hat,
    # die Region beim nächsten Start zurück.
    if created_local:
        have = set((await db.execute(select(OrgRegion.org_id))).scalars().all())
        for org_id in (await db.execute(select(Organization.id))).scalars().all():
            if org_id not in have:
                db.add(OrgRegion(org_id=org_id, region_id=region.id))

    await db.flush()
    from app.services.docker import set_local_node_id
    set_local_node_id(node.id)
    return node


async def grant_default_region(db: AsyncSession, org_id: int) -> None:
    """Neue Org bekommt die Standard-Region (idempotent)."""
    region = await get_default_region(db)
    if region is None:
        await ensure_local_node(db)
        region = await get_default_region(db)
    exists = (
        await db.execute(
            select(OrgRegion.id).where(OrgRegion.org_id == org_id, OrgRegion.region_id == region.id)
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(OrgRegion(org_id=org_id, region_id=region.id))
        await db.flush()


async def allowed_region_ids(db: AsyncSession, org_id: int) -> set[int]:
    rows = await db.execute(select(OrgRegion.region_id).where(OrgRegion.org_id == org_id))
    return set(rows.scalars().all())


async def node_for_server(db: AsyncSession, server: Server) -> Node:
    """Node eines Servers; NULL/unbekannt fällt auf den lokalen Node zurück."""
    if server.node_id is not None:
        node = (await db.execute(select(Node).where(Node.id == server.node_id))).scalar_one_or_none()
        if node is not None:
            return node
    node = await get_local_node(db)
    if node is None:
        node = await ensure_local_node(db)
    return node
