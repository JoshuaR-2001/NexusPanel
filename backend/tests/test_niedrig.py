"""Niedrig-Befunde: Sitzungen nach Passwortwechsel, fehlende Rechteprüfungen,
Upload-Kontingent, Host-Port-Bereich, Klon-Slug, mc-router-Netz."""

import pathlib

import pytest
import yaml
from sqlalchemy import select

from app.api import containers as containers_api
from app.core.config import settings
from app.models.org_template import OrgTemplate
from app.services.event_topics import may_subscribe
from app.services.traefik import allocate_ports, build_container_config, generate_labels, sync_allocated_ports

from tests.conftest import add_member, make_org, make_server, make_user, session_headers

NEU = "ein-ganz-neues-passwort-123"


# ---------- Passwortwechsel beendet andere Sitzungen ----------

async def test_passwortwechsel_macht_alte_sitzung_ungueltig(client, db):
    user = await make_user(db, "anna")
    alt = (await client.post("/api/auth/login", json={"username": "anna", "password": "passwort-egal"})).json()
    alt_kopf = {"Authorization": f"Bearer {alt['access_token']}"}
    assert (await client.get("/api/profile", headers=alt_kopf)).status_code == 200

    resp = await client.post("/api/profile/change-password", headers=alt_kopf,
                             json={"current_password": "passwort-egal", "new_password": NEU})
    assert resp.status_code == 200, resp.text
    neu_kopf = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    assert (await client.get("/api/profile", headers=alt_kopf)).status_code == 401   # gestohlene Sitzung tot
    assert (await client.get("/api/profile", headers=neu_kopf)).status_code == 200   # eigene läuft weiter
    assert (await client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {alt['refresh_token']}"})).status_code == 401


# ---------- Rechteprüfung statt bloßer Mitgliedschaft ----------

@pytest.fixture
async def rollen(db):
    org = await make_org(db, "alpha")
    server = await make_server(db, org, "s1")
    owner = await make_user(db, "owner")
    gast = await make_user(db, "gast")          # nur server.view
    buchhaltung = await make_user(db, "buch")   # billing.view, org.settings.view, kein server.view
    await add_member(db, owner, org, "owner")
    await add_member(db, gast, org, "guest")
    await add_member(db, buchhaltung, org, "billing")
    return org, server, owner, gast, buchhaltung


async def test_billing_braucht_billing_view(client, rollen):
    org, _, owner, gast, buch = rollen
    for pfad in ("usage", "summary", "invoices", "preview", "settings"):
        url = f"/api/orgs/{org.id}/billing/{pfad}"
        assert (await client.get(url, headers=session_headers(gast))).status_code == 403, pfad
        assert (await client.get(url, headers=session_headers(buch))).status_code == 200, pfad
        assert (await client.get(url, headers=session_headers(owner))).status_code == 200, pfad


async def test_activity_log_braucht_org_settings_view(client, rollen):
    org, _, owner, gast, buch = rollen
    url = f"/api/activity?org_id={org.id}"
    assert (await client.get(url, headers=session_headers(gast))).status_code == 403
    assert (await client.get(url, headers=session_headers(buch))).status_code == 200
    assert (await client.get("/api/activity", headers=session_headers(gast))).status_code == 200  # nur eigene


async def test_stats_brauchen_server_view(client, rollen, monkeypatch):
    org, server, owner, gast, buch = rollen
    monkeypatch.setattr("app.api.stats.get_container_stats", lambda *a, **kw: {"cpu_percent": 1})
    for pfad in ("stats", "stats/history"):
        url = f"/api/orgs/{org.id}/servers/{server.id}/{pfad}"
        assert (await client.get(url, headers=session_headers(buch))).status_code == 403, pfad
        assert (await client.get(url, headers=session_headers(gast))).status_code == 200, pfad


async def test_template_liste_braucht_template_view(client, rollen):
    org, _, owner, gast, buch = rollen
    url = f"/api/templates?org_id={org.id}"
    assert (await client.get(url, headers=session_headers(buch))).status_code == 403  # Mitglied ohne template.view
    assert (await client.get(url, headers=session_headers(owner))).status_code == 200


async def test_ticket_topic_braucht_ticket_view(db, rollen):
    from app.models.ticket import Ticket

    org, _, owner, gast, buch = rollen
    ticket = Ticket(org_id=org.id, user_id=owner.id, title="t", description="d")
    db.add(ticket)
    await db.commit()
    assert await may_subscribe(db, owner.id, f"ticket:{ticket.id}") is True
    assert await may_subscribe(db, gast.id, f"ticket:{ticket.id}") is False  # Mitglied ohne ticket.view
    support = await make_user(db, "support")
    await add_member(db, support, org, "support")
    assert await may_subscribe(db, support.id, f"ticket:{ticket.id}") is True


# ---------- Upload-Kontingent ----------

async def test_upload_kontingent_je_server(client, db, monkeypatch, tmp_path):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    server = await make_server(db, org, "s1")
    monkeypatch.setattr(containers_api, "_UPLOAD_ROOT", tmp_path)
    monkeypatch.setattr(settings, "upload_quota_mb_per_server", 1)
    url = f"/api/orgs/{org.id}/servers/{server.id}/uploads"
    kopf = session_headers(owner)

    ok = await client.post(url, headers=kopf, files={"file": ("a.bin", b"x" * (700 * 1024))})
    assert ok.status_code == 200, ok.text
    zu_viel = await client.post(url, headers=kopf, files={"file": ("b.bin", b"x" * (700 * 1024))})
    assert zu_viel.status_code == 413 and zu_viel.json()["error"]["code"] == "UPLOAD_QUOTA_EXCEEDED"
    assert sorted(p.name for p in (tmp_path / str(server.id)).iterdir()) == [ok.json()["filename"]]


# ---------- Host-Ports nur aus 25565–30000 ----------

def test_host_ports_nur_im_erlaubten_bereich():
    factorio = {"routing": "udp", "ports": [{"container": 34197, "protocol": "udp"}]}
    assert allocate_ports(factorio, set()) == {"34197/udp": 25565}
    boese = {"routing": "udp", "ports": [{"container": 3306, "protocol": "tcp"}, {"container": 8000, "protocol": "tcp"}]}
    assert allocate_ports(boese, set()) == {"3306/tcp": 25566, "8000/tcp": 25567}  # 25565/tcp = mc-router
    # Bestehende Server behalten ihre Zuweisung außerhalb des Bereichs (s7: 27016/udp).
    se = {"routing": "udp", "ports": [{"container": 27016, "protocol": "udp"}]}
    assert sync_allocated_ports(se, {"27016/udp": 27016}, set()) == {"27016/udp": 27016}
    cfg = build_container_config({**se, "slug": "se", "image": "img", "default_port": 27016, "environment": {}, "volumes": []},
                                 "s7-se", None, None, 1, 1024, allocated_ports={"27016/udp": 27016})
    assert cfg["ports"] == {"27016/udp": 27016}


# ---------- Klon eines System-Templates ----------

async def test_klon_bekommt_eigenen_slug(client, db):
    org = await make_org(db, "alpha")
    owner = await make_user(db, "owner")
    await add_member(db, owner, org, "owner")
    system = OrgTemplate(org_id=None, slug="minecraft_java", name="MC", image="itzg/minecraft-server", visibility="system")
    db.add(system)
    await db.commit()
    resp = await client.post(f"/api/orgs/{org.id}/templates/clone/{system.id}", headers=session_headers(owner), json={})
    assert resp.status_code == 201, resp.text
    assert resp.json()["slug"] == "minecraft_java-copy"
    assert (await db.execute(select(OrgTemplate).where(OrgTemplate.org_id == org.id))).scalar_one().slug != "minecraft_java"
    nochmal = await client.post(f"/api/orgs/{org.id}/templates/clone/{system.id}", headers=session_headers(owner), json={})
    assert nochmal.json()["slug"] == "minecraft_java-copy-copy"


# ---------- Compose: mc-router ohne internal, Traefik-Kennzeichen ----------

def test_compose_mc_router_nicht_im_internal_netz():
    compose = yaml.safe_load(pathlib.Path(__file__).resolve().parents[2].joinpath("docker-compose.yml").read_text())
    assert compose["services"]["mc-router"]["networks"] == ["docker_api", "proxy_network"]
    assert "docker_api" in compose["services"]["docker-socket-proxy"]["networks"]
    assert compose["networks"]["docker_api"] == {"internal": True}
    for name in ("backend", "frontend", "ntfy"):
        assert "nexus.traefik=true" in compose["services"][name]["labels"], name


def test_panel_container_tragen_traefik_kennzeichen():
    assert generate_labels("s1", "x.example.test", 8080, "http")["nexus.traefik"] == "true"
    assert "nexus.traefik" not in generate_labels("s1", "x.example.test", 25565, "tcp")  # mc-router, nicht Traefik
