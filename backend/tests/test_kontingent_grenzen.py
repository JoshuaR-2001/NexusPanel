"""Kontingent-Bypass: Ressourcenwerte ohne Grenzen, Orgs pro Nutzer unbegrenzt.

ram_limit_mb: 0 ergab einen Container ohne Speicherdeckel; negative Werte
blieben als Fehler-Zeile stehen und senkten die Org-Summe für alle weiteren
Server. Dazu konnte sich jeder Nutzer beliebig viele Orgs (je 4 Kerne, 8 GiB)
anlegen.
"""

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.models.server import Server
from app.schemas.runner import RunnerCreate
from app.schemas.server import ServerCreate, ServerUpdate
from app.services import nodes as nodes_service

from tests.conftest import add_member, make_org, make_user, session_headers


@pytest.mark.parametrize("feld,wert", [("ram_limit_mb", 0), ("ram_limit_mb", -4096), ("cpu_limit", 0),
                                       ("cpu_limit", -2), ("ram_limit_mb", 10**9), ("cpu_limit", 1000)])
def test_schemas_lehnen_unsinnige_werte_ab(feld, wert):
    for schema in (ServerCreate, RunnerCreate):
        with pytest.raises(ValidationError):
            schema(name="x", template_name="minecraft_java", **{feld: wert})
    with pytest.raises(ValidationError):
        ServerUpdate(**{feld: wert})


def test_schemas_nehmen_normale_werte_an():
    assert ServerCreate(name="x", template_name="t", cpu_limit=2, ram_limit_mb=4096).ram_limit_mb == 4096
    assert RunnerCreate(name="x").ram_limit_mb == 512
    assert ServerUpdate(cpu_limit=1).cpu_limit == 1


async def test_server_mit_ram_null_wird_abgewiesen_und_senkt_keine_summe(client, db):
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    await db.commit()
    kopf = session_headers(chef)
    for body in ({"ram_limit_mb": 0}, {"ram_limit_mb": -8192}, {"cpu_limit": 0}):
        resp = await client.post(f"/api/orgs/{org.id}/servers", headers=kopf,
                                 json={"name": "s", "template_name": "minecraft_java", **body})
        assert resp.status_code == 422, resp.text
    from sqlalchemy import select
    assert (await db.execute(select(Server))).scalars().all() == []


async def test_aenderung_auf_null_wird_abgewiesen(client, db):
    chef = await make_user(db, "chef", global_role="super_admin")
    org = await make_org(db, "Welt")
    await nodes_service.ensure_local_node(db)
    server = Server(org_id=org.id, name="s", template_name="minecraft_java", status="stopped", cpu_limit=1, ram_limit_mb=1024)
    db.add(server)
    await db.commit()
    resp = await client.put(f"/api/orgs/{org.id}/servers/{server.id}", headers=session_headers(chef), json={"ram_limit_mb": 0})
    assert resp.status_code == 422, resp.text


async def test_orgs_pro_nutzer_begrenzt(client, db, monkeypatch):
    monkeypatch.setattr(settings, "max_orgs_per_user", 2)
    nutzer = await make_user(db, "nutzer")
    kopf = session_headers(nutzer)
    for i in range(2):
        resp = await client.post("/api/orgs", headers=kopf, json={"name": f"Org {i}", "slug": f"org-{i}"})
        assert resp.status_code == 201, resp.text
    resp = await client.post("/api/orgs", headers=kopf, json={"name": "Org 2", "slug": "org-2"})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "ORG_LIMIT", resp.text

    # Mitgliedschaft ohne Owner-Rolle zählt nicht
    fremd = await make_org(db, "fremd")
    await add_member(db, nutzer, fremd, role_slug="member")
    nutzer2 = await make_user(db, "zwei")
    await add_member(db, nutzer2, fremd, role_slug="member")
    resp = await client.post("/api/orgs", headers=session_headers(nutzer2), json={"name": "Eigene", "slug": "eigene"})
    assert resp.status_code == 201, resp.text


async def test_super_admin_ohne_org_grenze(client, db, monkeypatch):
    monkeypatch.setattr(settings, "max_orgs_per_user", 1)
    chef = await make_user(db, "chef", global_role="super_admin")
    for i in range(3):
        resp = await client.post("/api/orgs", headers=session_headers(chef), json={"name": f"O{i}", "slug": f"o{i}"})
        assert resp.status_code == 201, resp.text
