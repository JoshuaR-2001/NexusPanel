"""Regionen und Nodes verwalten (nur Super-Admin) + Regionsliste für Orgs.

Ein Node ist Root-Zugriff auf einen Rechner — deshalb ausschließlich
Super-Admins, bewusst NICHT Super-Mods. API-Schlüssel erreichen diese
Endpunkte nicht (kein `api_key_access`, Standard ist „verboten“).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.base import get_db
from app.models.node import (
    NODE_STATUS_DISABLED,
    NODE_STATUS_OFFLINE,
    NODE_STATUS_ONLINE,
    NODE_STATUS_PENDING,
    Node,
    OrgRegion,
    Region,
)
from app.models.organization import OrgMembership, Organization
from app.models.server import Server
from app.models.user import User
from app.services import nodes as nodes_service
from app.services import wireguard

router = APIRouter(prefix="/api/admin", tags=["Admin Nodes"])
org_router = APIRouter(prefix="/api/orgs/{org_id}/regions", tags=["Regions"])

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
_NODE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.:-]{0,253}[A-Za-z0-9])?$")


def _require_super_admin(user: User) -> None:
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super-Admins verwalten Regionen und Nodes")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


# ── Schemas ─────────────────────────────────────────────────────────


class RegionCreate(BaseModel):
    slug: str
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class RegionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class NodeCreate(BaseModel):
    name: str
    region_id: int
    max_cpu_cores: int = Field(default=0, ge=0, le=4096)
    max_ram_mb: int = Field(default=0, ge=0, le=16 * 1024 * 1024)
    public_host: str | None = None


class NodeUpdate(BaseModel):
    region_id: int | None = None
    max_cpu_cores: int | None = Field(default=None, ge=0, le=4096)
    max_ram_mb: int | None = Field(default=None, ge=0, le=16 * 1024 * 1024)
    public_host: str | None = None
    disabled: bool | None = None


class OrgRegionsUpdate(BaseModel):
    region_ids: list[int]


# ── Darstellung ─────────────────────────────────────────────────────


async def _usage_by_node(db: AsyncSession) -> dict[int | None, tuple[int, int, int]]:
    """(Anzahl, CPU, RAM-MB) aller Server je Node in einer gruppierten Abfrage."""
    rows = await db.execute(
        select(
            Server.node_id,
            func.count(),
            func.coalesce(func.sum(Server.cpu_limit), 0),
            func.coalesce(func.sum(Server.ram_limit_mb), 0),
        ).group_by(Server.node_id)
    )
    # int(): MySQL liefert SUM als Decimal
    return {node_id: (int(n), int(cpu), int(ram)) for node_id, n, cpu, ram in rows.all()}


async def _node_dict(
    db: AsyncSession,
    node: Node,
    peers: dict[str, dict] | None = None,
    usage: dict[int | None, tuple[int, int, int]] | None = None,
) -> dict:
    if usage is None:
        usage = await _usage_by_node(db)
    server_count, used_cpu, used_ram = usage.get(node.id, (0, 0, 0))
    if node.is_local:  # Altbestand ohne node_id zählt zum lokalen Node
        n, cpu, ram = usage.get(None, (0, 0, 0))
        server_count, used_cpu, used_ram = server_count + n, used_cpu + cpu, used_ram + ram
    peer = (peers or {}).get(node.wg_public_key or "", {})
    return {
        "id": node.id,
        "name": node.name,
        "region_id": node.region_id,
        "is_local": node.is_local,
        "status": node.status,
        "wg_ip": node.wg_ip,
        "public_host": node.public_host,
        "max_cpu_cores": node.max_cpu_cores,
        "max_ram_mb": node.max_ram_mb,
        "used_cpu_cores": used_cpu,
        "used_ram_mb": used_ram,
        "server_count": server_count,
        "last_seen_at": _iso(node.last_seen_at),
        "last_handshake": peer.get("latest_handshake"),
        "created_at": _iso(node.created_at),
    }


def _region_dict(region: Region, nodes: list[dict], org_count: int, org_ids: list[int] | None = None) -> dict:
    return {
        "org_ids": sorted(org_ids or []),
        "id": region.id,
        "slug": region.slug,
        "name": region.name,
        "description": region.description,
        "enabled": region.enabled,
        "is_default": region.is_default,
        "org_count": org_count,
        "nodes": nodes,
    }


async def _get_region(db: AsyncSession, region_id: int) -> Region:
    region = (await db.execute(select(Region).where(Region.id == region_id))).scalar_one_or_none()
    if region is None:
        raise NotFoundError("Region", region_id)
    return region


async def _get_node(db: AsyncSession, node_id: int) -> Node:
    node = (await db.execute(select(Node).where(Node.id == node_id))).scalar_one_or_none()
    if node is None:
        raise NotFoundError("Node", node_id)
    return node


def _clean_host(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if not _HOST.match(value):
        raise AppError("VALIDATION_ERROR", "Öffentliche Adresse: nur Hostname oder IP", 400)
    return value


# ── Regionen ────────────────────────────────────────────────────────


@router.get("/regions")
async def list_regions(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    _require_super_admin(user)
    await nodes_service.ensure_local_node(db)
    peers = await wireguard.peer_status()
    regions = (await db.execute(select(Region).order_by(Region.id))).scalars().all()
    nodes = (await db.execute(select(Node).order_by(Node.id))).scalars().all()
    grants: dict[int, list[int]] = {}
    for region_id, org_id in (await db.execute(select(OrgRegion.region_id, OrgRegion.org_id))).all():
        grants.setdefault(region_id, []).append(org_id)
    usage = await _usage_by_node(db)
    out = []
    for region in regions:
        node_dicts = [await _node_dict(db, n, peers, usage) for n in nodes if n.region_id == region.id]
        org_ids = grants.get(region.id, [])
        out.append(_region_dict(region, node_dicts, len(org_ids), org_ids))
    return {
        "regions": out,
        "wireguard": {
            "configured": wireguard.is_configured(),
            "endpoint": wireguard.settings.wg_endpoint or None,
            "subnet": wireguard.settings.wg_subnet,
        },
    }


@router.post("/regions", status_code=201)
async def create_region(
    data: RegionCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    _require_super_admin(user)
    slug = data.slug.strip().lower()
    if not _SLUG.match(slug):
        raise AppError("VALIDATION_ERROR", "Kürzel: nur a–z, 0–9 und Bindestrich (max. 50)", 400)
    if (await db.execute(select(Region.id).where(Region.slug == slug))).scalar_one_or_none() is not None:
        raise ConflictError("Dieses Regions-Kürzel ist bereits vergeben")
    region = Region(slug=slug, name=data.name.strip(), description=data.description, enabled=True)
    db.add(region)
    await db.flush()
    await log_activity(db, user.id, "region.create", "region", region.id, region.name)
    return _region_dict(region, [], 0)


@router.patch("/regions/{region_id}")
async def update_region(
    region_id: int,
    data: RegionUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _require_super_admin(user)
    region = await _get_region(db, region_id)
    updates = data.model_dump(exclude_unset=True)
    if updates.get("enabled") is False and region.is_default:
        raise AppError("VALIDATION_ERROR", "Die Standard-Region kann nicht deaktiviert werden", 400)
    for key, value in updates.items():
        if value is None and key in ("name", "enabled"):
            continue  # Pflichtfelder: „null“ heißt „nicht ändern“
        setattr(region, key, value.strip() if key == "name" and isinstance(value, str) else value)
    await db.flush()
    await log_activity(db, user.id, "region.update", "region", region.id, region.name, details=updates)
    nodes = (await db.execute(select(Node).where(Node.region_id == region.id))).scalars().all()
    count = (
        await db.execute(select(func.count()).select_from(OrgRegion).where(OrgRegion.region_id == region.id))
    ).scalar() or 0
    usage = await _usage_by_node(db)
    return _region_dict(region, [await _node_dict(db, n, usage=usage) for n in nodes], count)


@router.delete("/regions/{region_id}", status_code=204, response_class=Response)
async def delete_region(
    region_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Response:
    _require_super_admin(user)
    region = await _get_region(db, region_id)
    if region.is_default:
        raise AppError("VALIDATION_ERROR", "Die Standard-Region kann nicht gelöscht werden", 400)
    has_nodes = (await db.execute(select(Node.id).where(Node.region_id == region.id).limit(1))).first()
    if has_nodes:
        raise ConflictError("Region enthält noch Nodes")
    await db.execute(delete(OrgRegion).where(OrgRegion.region_id == region.id))
    await log_activity(db, user.id, "region.delete", "region", region.id, region.name)
    await db.delete(region)
    return Response(status_code=204)


class RegionOrgsUpdate(BaseModel):
    org_ids: list[int]


@router.put("/regions/{region_id}/orgs")
async def set_region_orgs(
    region_id: int,
    data: RegionOrgsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Welche Organisationen diese Region nutzen dürfen (vollständige Liste).

    Dieselbe Freigabe wie `PUT /orgs/{id}/regions`, nur von der Region aus
    gesehen. Entzug wirkt auch hier nur nach vorn.
    """
    _require_super_admin(user)
    region = await _get_region(db, region_id)
    wanted = set(data.org_ids)
    known = (
        set((await db.execute(select(Organization.id).where(Organization.id.in_(wanted)))).scalars().all())
        if wanted else set()
    )
    if known != wanted:
        raise AppError("VALIDATION_ERROR", "Unbekannte Organisation in der Liste", 400)
    current = set(
        (await db.execute(select(OrgRegion.org_id).where(OrgRegion.region_id == region.id))).scalars().all()
    )
    for org_id in wanted - current:
        db.add(OrgRegion(org_id=org_id, region_id=region.id))
    if current - wanted:
        await db.execute(
            delete(OrgRegion).where(OrgRegion.region_id == region.id, OrgRegion.org_id.in_(current - wanted))
        )
    await db.flush()
    await log_activity(
        db, user.id, "region.orgs", "region", region.id, region.name, details={"org_ids": sorted(wanted)}
    )
    return {"org_ids": sorted(wanted)}


# ── Nodes ───────────────────────────────────────────────────────────


async def _issue_config(db: AsyncSession, node: Node) -> dict:
    """Neues Schlüsselpaar vergeben, Peer melden, `.conf` liefern (einmalig)."""
    master_key = await wireguard.master_public_key()
    private_key, public_key = wireguard.generate_keypair()
    node.wg_public_key = public_key
    await db.flush()
    await wireguard.sync_peers(db)
    return {"filename": f"{node.name}.conf", "config": wireguard.build_conf(node, private_key, master_key)}


@router.post("/nodes", status_code=201)
async def create_node(
    data: NodeCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    """Slave anlegen. Antwort enthält einmalig die `<name>.conf`."""
    _require_super_admin(user)
    wireguard.require_configured()
    name = data.name.strip().lower()
    if not _NODE_NAME.match(name):
        raise AppError("VALIDATION_ERROR", "Name: nur a–z, 0–9 und Bindestrich (max. 63)", 400)
    if (await db.execute(select(Node.id).where(Node.name == name))).scalar_one_or_none() is not None:
        raise ConflictError("Dieser Node-Name ist bereits vergeben")
    await _get_region(db, data.region_id)

    # Die Node-ID bestimmt Docker-Subnetz und Weiterleitungs-Port (max. 254).
    # Vorher prüfen — sonst wäre die ID verbraucht, bevor der Fehler käme.
    highest = (await db.execute(select(func.max(Node.id)))).scalar() or 0
    if highest >= wireguard.MAX_NODE_ID:
        raise AppError("NODE_LIMIT", f"Mehr als {wireguard.MAX_NODE_ID} Nodes werden nicht unterstützt", 400)

    node = Node(
        region_id=data.region_id,
        name=name,
        is_local=False,
        status=NODE_STATUS_PENDING,
        wg_ip=await wireguard.next_free_ip(db),
        public_host=_clean_host(data.public_host),
        max_cpu_cores=data.max_cpu_cores,
        max_ram_mb=data.max_ram_mb,
    )
    db.add(node)
    await db.flush()
    wireguard.node_docker_subnet(node.id)  # wirft, wenn die ID nicht mehr ins Schema passt
    conf = await _issue_config(db, node)
    await log_activity(db, user.id, "node.create", "node", node.id, node.name)
    return {"node": await _node_dict(db, node), **conf}


@router.post("/nodes/{node_id}/rekey")
async def rekey_node(
    node_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    """Schlüssel neu erzeugen — die alte `.conf` wird damit ungültig."""
    _require_super_admin(user)
    node = await _get_node(db, node_id)
    if node.is_local:
        raise AppError("VALIDATION_ERROR", "Der lokale Node hat keine WireGuard-Konfiguration", 400)
    conf = await _issue_config(db, node)
    await log_activity(db, user.id, "node.rekey", "node", node.id, node.name)
    return {"node": await _node_dict(db, node), **conf}


@router.patch("/nodes/{node_id}")
async def update_node(
    node_id: int,
    data: NodeUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _require_super_admin(user)
    node = await _get_node(db, node_id)
    updates = data.model_dump(exclude_unset=True)
    if "region_id" in updates and updates["region_id"] is not None:
        await _get_region(db, updates["region_id"])
        node.region_id = updates["region_id"]
    for key in ("max_cpu_cores", "max_ram_mb"):
        if updates.get(key) is not None:
            setattr(node, key, updates[key])
    if "public_host" in updates:
        node.public_host = _clean_host(updates["public_host"])
    if updates.get("disabled") is not None:
        if node.is_local:
            raise AppError("VALIDATION_ERROR", "Der lokale Node kann nicht deaktiviert werden", 400)
        if updates["disabled"]:
            node.status = NODE_STATUS_DISABLED
        elif node.status == NODE_STATUS_DISABLED:
            # Der Heartbeat stellt binnen 30 s „online“ fest, falls erreichbar.
            node.status = NODE_STATUS_OFFLINE if node.last_seen_at else NODE_STATUS_PENDING
        await db.flush()
        # Beim Deaktivieren muss der Tunnel wirklich zu sein — schlägt die
        # Meldung an den wg-Dienst fehl, scheitert die ganze Aktion (Rollback).
        await wireguard.sync_peers(db, strict=bool(updates["disabled"]) and wireguard.is_configured())
    await db.flush()
    safe = {k: v for k, v in updates.items()}
    await log_activity(db, user.id, "node.update", "node", node.id, node.name, details=safe)
    return await _node_dict(db, node)


@router.delete("/nodes/{node_id}", status_code=204, response_class=Response)
async def delete_node(
    node_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Response:
    _require_super_admin(user)
    node = await _get_node(db, node_id)
    if node.is_local:
        raise AppError("VALIDATION_ERROR", "Der lokale Node kann nicht gelöscht werden", 400)
    has_servers = (await db.execute(select(Server.id).where(Server.node_id == node.id).limit(1))).first()
    if has_servers:
        raise ConflictError("Auf diesem Node liegen noch Server — zuerst umziehen oder löschen")
    if (await db.execute(select(Server.id).where(Server.status == "migrating").limit(1))).first():
        raise ConflictError("Es läuft gerade ein Umzug — bitte danach erneut versuchen")
    await log_activity(db, user.id, "node.delete", "node", node.id, node.name)
    await db.delete(node)
    await db.flush()
    await wireguard.sync_peers(db, strict=wireguard.is_configured())
    return Response(status_code=204)


# ── Regionen einer Org ──────────────────────────────────────────────


@router.get("/orgs/{org_id}/regions")
async def get_org_regions(
    org_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    _require_super_admin(user)
    return {"region_ids": sorted(await nodes_service.allowed_region_ids(db, org_id))}


@router.put("/orgs/{org_id}/regions")
async def set_org_regions(
    org_id: int,
    data: OrgRegionsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Erlaubte Regionen einer Org setzen (vollständige Liste).

    Entzug wirkt nur nach vorn: Server, die schon in einer entzogenen Region
    laufen, bleiben dort und bedienbar.
    """
    _require_super_admin(user)
    org = (await db.execute(select(Organization).where(Organization.id == org_id))).scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organisation", org_id)
    wanted = set(data.region_ids)
    known = set((await db.execute(select(Region.id).where(Region.id.in_(wanted)))).scalars().all()) if wanted else set()
    if known != wanted:
        raise AppError("VALIDATION_ERROR", "Unbekannte Region in der Liste", 400)
    current = await nodes_service.allowed_region_ids(db, org_id)
    for region_id in wanted - current:
        db.add(OrgRegion(org_id=org_id, region_id=region_id))
    if current - wanted:
        await db.execute(
            delete(OrgRegion).where(OrgRegion.org_id == org_id, OrgRegion.region_id.in_(current - wanted))
        )
    await db.flush()
    await log_activity(
        db, user.id, "org.regions", "organization", org.id, org.name, org_id,
        details={"region_ids": sorted(wanted)},
    )
    return {"region_ids": sorted(wanted)}


@org_router.get("")
async def list_org_regions(
    org_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Regionen, die diese Org nutzen darf — für die Auswahl beim Erstellen/Umziehen."""
    allowed = await nodes_service.allowed_region_ids(db, org_id)
    if not allowed:
        return []
    regions = (
        await db.execute(
            select(Region).where(Region.id.in_(allowed), Region.enabled.is_(True)).order_by(Region.id)
        )
    ).scalars().all()
    nodes_by_region: dict[int, list[Node]] = {}
    for n in (await db.execute(select(Node).where(Node.region_id.in_(allowed)))).scalars().all():
        nodes_by_region.setdefault(n.region_id, []).append(n)
    out = []
    for region in regions:
        nodes = nodes_by_region.get(region.id, [])
        out.append(
            {
                "id": region.id,
                "slug": region.slug,
                "name": region.name,
                "description": region.description,
                "is_default": region.is_default,
                # Bewusst nur ja/nein — Auslastung und Rechnernamen gehen Orgs nichts an.
                "available": any(n.status == NODE_STATUS_ONLINE for n in nodes),
                "is_master": any(n.is_local for n in nodes),
            }
        )
    return out


@org_router.get("/servers")
async def list_org_server_regions(
    org_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership | None = Depends(get_org_membership),
    db: AsyncSession = Depends(get_db),
) -> dict[str, dict]:
    """Region je Server dieser Org: {server_id: {region_id, region_name}}.

    Für die Server-Liste. Wie überall in der Org-Sicht ohne Node-Namen.
    """
    servers = (await db.execute(select(Server.id, Server.node_id).where(Server.org_id == org_id))).all()
    nodes = {n.id: n for n in (await db.execute(select(Node))).scalars().all()}
    regions = {r.id: r for r in (await db.execute(select(Region))).scalars().all()}
    local = next((n for n in nodes.values() if n.is_local), None)
    out: dict[str, dict] = {}
    for server_id, node_id in servers:
        node = nodes.get(node_id) or local
        region = regions.get(node.region_id) if node else None
        if region is not None:
            out[str(server_id)] = {"region_id": region.id, "region_name": region.name}
    return out
