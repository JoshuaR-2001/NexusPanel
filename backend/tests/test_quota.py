"""Kontingent- und Platzierungsprüfung (services/quota.py, services/nodes.py)."""

import pytest

from app.core.errors import AppError
from app.models.node import NODE_STATUS_OFFLINE, NODE_STATUS_ONLINE, Node, OrgRegion, Region
from app.models.server import Server
from app.services import nodes as nodes_service
from app.services import quota

from tests.conftest import make_org


async def _server(db, org, name, *, cpu=1, ram=1024, node_id=None):
    s = Server(org_id=org.id, name=name, template_name="minecraft_java", cpu_limit=cpu,
               ram_limit_mb=ram, node_id=node_id, status="stopped")
    db.add(s)
    await db.commit()
    await db.refresh(s)
    return s


async def _region(db, slug, *, nodes=1, cpu=0, ram=0, status=NODE_STATUS_ONLINE, enabled=True):
    region = Region(slug=slug, name=slug.upper(), enabled=enabled)
    db.add(region)
    await db.flush()
    made = []
    for i in range(nodes):
        n = Node(region_id=region.id, name=f"{slug}-{i}", wg_ip=f"10.77.{region.id}.{i + 2}",
                 status=status, max_cpu_cores=cpu, max_ram_mb=ram)
        db.add(n)
        made.append(n)
    await db.commit()
    return region, made


async def _grant(db, org, region):
    db.add(OrgRegion(org_id=org.id, region_id=region.id))
    await db.commit()


async def test_ensure_local_node_is_idempotent_and_backfills(db):
    org = await make_org(db, "alpha")
    server = await _server(db, org, "alt")
    assert server.node_id is None

    node = await nodes_service.ensure_local_node(db)
    await db.commit()
    again = await nodes_service.ensure_local_node(db)
    await db.commit()

    assert node.id == again.id and node.is_local and node.status == NODE_STATUS_ONLINE
    await db.refresh(server)
    assert server.node_id == node.id
    assert await nodes_service.allowed_region_ids(db, org.id) == {node.region_id}


async def test_revoked_default_region_is_not_regranted(db):
    org_a = await make_org(db, "alpha")
    org_b = await make_org(db, "beta")
    node = await nodes_service.ensure_local_node(db)
    await db.commit()
    # Super-Admin entzieht org_b die Standard-Region
    grant = (await db.execute(
        OrgRegion.__table__.select().where(OrgRegion.org_id == org_b.id)
    )).first()
    await db.execute(OrgRegion.__table__.delete().where(OrgRegion.id == grant.id))
    await db.commit()

    await nodes_service.ensure_local_node(db)
    await db.commit()
    assert await nodes_service.allowed_region_ids(db, org_b.id) == set()
    assert await nodes_service.allowed_region_ids(db, org_a.id) == {node.region_id}


async def test_placement_defaults_to_local_node(db):
    org = await make_org(db, "alpha")
    local = await nodes_service.ensure_local_node(db)
    await db.commit()
    node = await quota.check_placement(db, org, 1, 1024)
    assert node.id == local.id


async def test_org_limit_counts_across_all_regions(db):
    org = await make_org(db, "alpha")  # 16 CPU, 65536 MB, 10 Container
    local = await nodes_service.ensure_local_node(db)
    region, (remote,) = await _region(db, "nbg")
    await _grant(db, org, region)
    await _server(db, org, "a", cpu=8, ram=30000, node_id=local.id)
    await _server(db, org, "b", cpu=6, ram=30000, node_id=remote.id)

    # 14 von 16 CPU belegt — verteilt auf zwei Regionen
    await quota.check_placement(db, org, 2, 1024, region_id=region.id)
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 3, 1024, region_id=region.id)
    assert exc.value.code == "RESOURCE_LIMIT" and "CPU" in exc.value.message
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 6000)
    assert exc.value.code == "RESOURCE_LIMIT" and "RAM" in exc.value.message


async def test_container_limit(db):
    org = await make_org(db, "alpha")
    org.max_containers = 1
    await nodes_service.ensure_local_node(db)
    await db.commit()
    await _server(db, org, "a")
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512)
    assert exc.value.code == "RESOURCE_LIMIT" and "Container" in exc.value.message


async def test_region_must_be_granted_and_enabled(db):
    org = await make_org(db, "alpha")
    await nodes_service.ensure_local_node(db)
    region, _ = await _region(db, "nbg")
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512, region_id=region.id)
    assert exc.value.code == "REGION_NOT_ALLOWED" and exc.value.status_code == 403

    await _grant(db, org, region)
    await quota.check_placement(db, org, 1, 512, region_id=region.id)

    region.enabled = False
    await db.commit()
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512, region_id=region.id)
    assert exc.value.code == "REGION_DISABLED"

    # Unbekannte Region sieht aus wie eine nicht freigegebene — kein Durchprobieren von IDs
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512, region_id=99999)
    assert exc.value.code == "REGION_NOT_ALLOWED" and "NBG" not in exc.value.message


async def test_node_capacity_and_pick_most_free(db):
    org = await make_org(db, "alpha")
    other = await make_org(db, "beta")
    await nodes_service.ensure_local_node(db)
    region, (n1, n2) = await _region(db, "nbg", nodes=2, cpu=4, ram=8192)
    await _grant(db, org, region)
    await _grant(db, other, region)
    # Fremde Org belegt n1 fast voll — Node-Kapazität gilt org-übergreifend
    await _server(db, other, "x", cpu=3, ram=7000, node_id=n1.id)

    picked = await quota.check_placement(db, org, 1, 1024, region_id=region.id)
    assert picked.id == n2.id  # mehr freier RAM

    await _server(db, org, "y", cpu=4, ram=8000, node_id=n2.id)
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 2, 2048, region_id=region.id)
    assert exc.value.code == "NODE_CAPACITY"


async def test_offline_nodes_are_skipped(db):
    org = await make_org(db, "alpha")
    await nodes_service.ensure_local_node(db)
    region, (n1,) = await _region(db, "nbg", status=NODE_STATUS_OFFLINE)
    await _grant(db, org, region)
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512, region_id=region.id)
    assert exc.value.code == "NODE_OFFLINE" and exc.value.status_code == 503


async def test_resize_checks_org_and_node(db):
    org = await make_org(db, "alpha")
    await nodes_service.ensure_local_node(db)
    region, (n1,) = await _region(db, "nbg", cpu=4, ram=8192)
    await _grant(db, org, region)
    s = await _server(db, org, "a", cpu=2, ram=4096, node_id=n1.id)
    await _server(db, org, "b", cpu=1, ram=2048, node_id=n1.id)

    await quota.check_resize(db, org, s, 1, 1024)        # verkleinern: immer ok
    await quota.check_resize(db, org, s, 3, 6144)        # passt genau
    with pytest.raises(AppError) as exc:
        await quota.check_resize(db, org, s, 4, 4096)    # Node: 4+1 > 4
    assert exc.value.code == "NODE_CAPACITY"

    org.max_ram_mb = 7000
    await db.commit()
    with pytest.raises(AppError) as exc:
        await quota.check_resize(db, org, s, 2, 6000)    # Org: 6000+2048 > 7000
    assert exc.value.code == "RESOURCE_LIMIT"


async def test_migration_excludes_own_server_and_source_node(db):
    org = await make_org(db, "alpha")
    org.max_containers = 1
    org.max_cpu_cores = 2
    local = await nodes_service.ensure_local_node(db)
    region, (n1,) = await _region(db, "nbg")
    await _grant(db, org, region)
    s = await _server(db, org, "a", cpu=2, ram=2048, node_id=local.id)

    # Umzug des einzigen Servers: zählt nicht doppelt gegen das Org-Limit
    node = await quota.check_placement(
        db, org, s.cpu_limit, s.ram_limit_mb, region_id=region.id,
        exclude_server_id=s.id, exclude_node_id=local.id,
    )
    assert node.id == n1.id


async def test_not_granted_region_error_hides_name_and_state(db):
    org = await make_org(db, "alpha")
    await nodes_service.ensure_local_node(db)
    region, _ = await _region(db, "geheim", enabled=False)
    with pytest.raises(AppError) as exc:
        await quota.check_placement(db, org, 1, 512, region_id=region.id)
    # nicht freigegeben schlägt „deaktiviert“ — und der Name bleibt verborgen
    assert exc.value.code == "REGION_NOT_ALLOWED" and "GEHEIM" not in exc.value.message


async def test_default_region_is_granted_only_on_first_run(db):
    await nodes_service.ensure_local_node(db)
    await db.commit()
    spaeter = await make_org(db, "spaeter")      # ohne grant_default_region angelegt
    await nodes_service.ensure_local_node(db)
    await db.commit()
    assert await nodes_service.allowed_region_ids(db, spaeter.id) == set()
