"""Eingeschränkte API-Schlüssel (`Authorization: Bearer nxp_…`).

Geprüft wird das Sicherheitsversprechen aus docs/API_KEYS.md:
- Klartext nur einmal bei der Erstellung, in der DB nur Hash + Präfix.
- Nur freigegebene Endpunkte, nur mit passendem Scope, nur in gebundenen Orgs.
- Wirksame Rechte = Rolle des Besitzers ∩ Scopes (auch für Super-Admins).
- Server löschen geht mit einem Schlüssel nie, Schlüssel verwalten auch nicht.
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.activity_log import ActivityLog
from app.models.api_key import ApiKey
from app.models.server import Server
from tests.conftest import (
    add_member,
    bearer,
    make_org,
    make_server,
    make_user,
    session_headers,
)


async def new_snapshot(db) -> None:
    """Transaktion der Test-Sitzung beenden, damit sie Commits der App sieht
    (MySQL REPEATABLE READ). `commit` statt `rollback`: kein Expire."""
    await db.commit()


def message(resp) -> str:
    return resp.json()["error"]["message"]


async def create_key(client, user, *, scopes, org_ids, name="ci-bot", **extra):
    resp = await client.post(
        "/api/api-keys",
        json={"name": name, "scopes": scopes, "org_ids": org_ids, **extra},
        headers=session_headers(user),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
async def setup(db):
    """Alice ist Owner in Org A und B; in A liegen zwei Server."""
    user = await make_user(db, "alice")
    org_a = await make_org(db, "OrgA")
    org_b = await make_org(db, "OrgB")
    await add_member(db, user, org_a, "owner")
    await add_member(db, user, org_b, "owner")
    s1 = await make_server(db, org_a, "survival")
    s2 = await make_server(db, org_a, "creative")
    s_b = await make_server(db, org_b, "fremd")
    return {"user": user, "a": org_a, "b": org_b, "s1": s1, "s2": s2, "sb": s_b}


# ---------------------------------------------------------------------------
# Anlegen, Auflisten, Widerrufen
# ---------------------------------------------------------------------------


async def test_create_returns_key_once_and_stores_only_hash(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])

    key = data["key"]
    assert key.startswith("nxp_") and len(key) >= 40
    assert data["prefix"] == key[:12]
    assert data["scopes"] == ["lesen"]
    assert data["org_ids"] == [setup["a"].id]

    await new_snapshot(db)
    row = (await db.execute(select(ApiKey))).scalar_one()
    assert row.key_hash == hashlib.sha256(key.encode()).hexdigest()
    assert key not in json.dumps({c.name: str(getattr(row, c.name)) for c in ApiKey.__table__.columns})

    listing = await client.get("/api/api-keys", headers=session_headers(setup["user"]))
    assert listing.status_code == 200
    [eintrag] = listing.json()
    assert eintrag["prefix"] == data["prefix"]
    assert "key" not in eintrag and "key_hash" not in eintrag


@pytest.mark.parametrize(
    "body",
    [
        {"scopes": [], "org_ids": "A"},
        {"scopes": ["root"], "org_ids": "A"},
        {"scopes": ["lesen"], "org_ids": "LEER"},
        {"scopes": ["lesen"], "org_ids": "FREMD"},
    ],
)
async def test_create_validates_scopes_and_orgs(client, db, setup, body):
    fremd = await make_org(db, "Fremd")
    org_ids = {"A": [setup["a"].id], "FREMD": [fremd.id], "LEER": []}[body["org_ids"]]
    resp = await client.post(
        "/api/api-keys",
        json={"name": "x", "scopes": body["scopes"], "org_ids": org_ids},
        headers=session_headers(setup["user"]),
    )
    assert resp.status_code in (400, 403, 422), resp.text
    await new_snapshot(db)
    assert (await db.execute(select(ApiKey))).first() is None


async def test_revoked_key_is_rejected(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers"
    assert (await client.get(url, headers=bearer(data["key"]))).status_code == 200

    resp = await client.delete(f"/api/api-keys/{data['id']}", headers=session_headers(setup["user"]))
    assert resp.status_code == 204
    assert (await client.get(url, headers=bearer(data["key"]))).status_code == 401
    [eintrag] = (await client.get("/api/api-keys", headers=session_headers(setup["user"]))).json()
    assert eintrag["revoked_at"] is not None


async def test_expired_key_is_rejected(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id], expires_in_days=1)
    await new_snapshot(db)
    row = await db.get(ApiKey, data["id"])
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db.commit()
    resp = await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))
    assert resp.status_code == 401


async def test_key_of_deactivated_user_is_rejected(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    setup["user"].is_active = False
    db.add(setup["user"])
    await db.commit()
    resp = await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))
    assert resp.status_code == 401


async def test_wrong_secret_with_valid_prefix_is_rejected(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    falsch = data["key"][:12] + "X" * (len(data["key"]) - 12)
    resp = await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(falsch))
    assert resp.status_code == 401


async def test_users_cannot_see_or_revoke_foreign_keys(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    other = await make_user(db, "mallory")
    assert (await client.get("/api/api-keys", headers=session_headers(other))).json() == []
    resp = await client.delete(f"/api/api-keys/{data['id']}", headers=session_headers(other))
    assert resp.status_code == 404
    resp = await client.get("/api/api-keys?all=true", headers=session_headers(other))
    assert resp.status_code == 403


async def test_super_admin_lists_and_revokes_all_keys(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    admin = await make_user(db, "root", global_role="super_admin")
    listing = (await client.get("/api/api-keys?all=true", headers=session_headers(admin))).json()
    assert [(k["prefix"], k["username"]) for k in listing] == [(data["prefix"], "alice")]
    resp = await client.delete(f"/api/api-keys/{data['id']}", headers=session_headers(admin))
    assert resp.status_code == 204


# ---------------------------------------------------------------------------
# Durchsetzung: Endpunkt-Freigabe, Scope, Org-Bindung, Rollen-Schnittmenge
# ---------------------------------------------------------------------------


async def test_key_reads_servers_of_bound_org(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    resp = await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))
    assert resp.status_code == 200
    assert {s["name"] for s in resp.json()} == {"survival", "creative"}


async def test_key_is_bound_to_its_orgs(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    resp = await client.get(f"/api/orgs/{setup['b'].id}/servers", headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "Organisation" in message(resp)


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/auth/me"),
        ("GET", "/api/profile"),
        ("GET", "/api/orgs"),
        ("GET", "/api/api-keys"),
        ("POST", "/api/api-keys"),
        ("GET", "/api/admin/health"),
        ("PUT", "/api/orgs/{a}/servers/{s1}"),
        ("POST", "/api/orgs/{a}/servers/{s1}/transfer"),
    ],
)
async def test_key_only_works_on_allowlisted_endpoints(client, setup, method, path):
    data = await create_key(
        client, setup["user"], scopes=["lesen", "aktionen", "erstellen", "rcon"], org_ids=[setup["a"].id]
    )
    url = path.format(a=setup["a"].id, s1=setup["s1"].id)
    resp = await client.request(method, url, headers=bearer(data["key"]), json={})
    assert resp.status_code == 403, (url, resp.status_code, resp.text)
    assert "nicht freigegeben" in message(resp)


async def test_key_can_never_delete_servers(client, db, setup):
    data = await create_key(
        client, setup["user"], scopes=["lesen", "aktionen", "erstellen", "rcon"], org_ids=[setup["a"].id]
    )
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}"
    resp = await client.delete(url, headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "gelöscht" in message(resp)
    await new_snapshot(db)
    assert await db.get(Server, setup["s1"].id) is not None


async def test_scope_is_required(client, setup, monkeypatch):
    aufrufe = []
    monkeypatch.setattr("app.api.containers.restart_container", lambda cid, **kw: aufrufe.append(cid) or True)
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/action"
    resp = await client.post(url, json={"action": "restart"}, headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "Scope 'aktionen'" in message(resp)
    assert aufrufe == []


async def test_action_with_scope_runs_and_is_logged_with_prefix(client, db, setup, monkeypatch):
    aufrufe = []
    monkeypatch.setattr("app.api.containers.restart_container", lambda cid, **kw: aufrufe.append(cid) or True)
    monkeypatch.setattr("app.api.containers.get_panel_status", lambda cid, **kw: "running")
    data = await create_key(client, setup["user"], scopes=["aktionen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/action"
    resp = await client.post(url, json={"action": "restart"}, headers=bearer(data["key"]))
    assert resp.status_code == 200, resp.text
    assert aufrufe == ["c0ffee"]

    await new_snapshot(db)
    eintrag = (await db.execute(select(ActivityLog).where(ActivityLog.action == "server.restart"))).scalar_one()
    assert json.loads(eintrag.details)["api_key"] == data["prefix"]


async def test_effective_rights_are_role_intersected_with_scopes(client, db, setup, monkeypatch):
    """Ein Viewer bekommt mit Scope `aktionen` trotzdem keinen Neustart."""
    monkeypatch.setattr("app.api.containers.restart_container", lambda cid, **kw: True)
    viewer = await make_user(db, "viewer")
    await add_member(db, viewer, setup["a"], "viewer")
    data = await create_key(client, viewer, scopes=["lesen", "aktionen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/action"
    resp = await client.post(url, json={"action": "restart"}, headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "Berechtigung fehlt: server.restart" in message(resp)
    resp = await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))
    assert resp.status_code == 200


async def test_super_admin_key_is_restricted_too(client, db, setup):
    admin = await make_user(db, "root", global_role="super_admin")
    data = await create_key(client, admin, scopes=["lesen"], org_ids=[setup["a"].id])
    assert (await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))).status_code == 200
    assert (await client.get(f"/api/orgs/{setup['b'].id}/servers", headers=bearer(data["key"]))).status_code == 403
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/action"
    resp = await client.post(url, json={"action": "stop"}, headers=bearer(data["key"]))
    assert resp.status_code == 403


async def test_super_admin_key_has_no_bypass_inside_its_scopes(client, db, setup, monkeypatch):
    """Scope `aktionen` + Super-Admin: Start/Stop ja, aber nur das — kein Löschen, kein Bearbeiten."""
    monkeypatch.setattr("app.api.containers.stop_container", lambda cid, **kw: True)
    admin = await make_user(db, "root", global_role="super_admin")
    data = await create_key(client, admin, scopes=["aktionen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}"
    resp = await client.post(url + "/action", json={"action": "stop"}, headers=bearer(data["key"]))
    assert resp.status_code == 200, resp.text
    assert (await client.get(url, headers=bearer(data["key"]))).status_code == 403  # kein `lesen`


async def test_rcon_needs_rcon_scope(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen", "aktionen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/rcon"
    resp = await client.post(url, json={"command": "say hallo"}, headers=bearer(data["key"]))
    assert resp.status_code == 403


async def test_create_server_needs_create_scope(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen", "aktionen"], org_ids=[setup["a"].id])
    resp = await client.post(
        f"/api/orgs/{setup['a'].id}/servers",
        json={"name": "neu", "template_name": "minecraft_java"},
        headers=bearer(data["key"]),
    )
    assert resp.status_code == 403


async def test_query_org_endpoints_require_bound_org(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    headers = bearer(data["key"])
    assert (await client.get("/api/activity", headers=headers)).status_code == 403
    assert (await client.get(f"/api/activity?org_id={setup['b'].id}", headers=headers)).status_code == 403
    assert (await client.get(f"/api/activity?org_id={setup['a'].id}", headers=headers)).status_code == 200
    assert (await client.get("/api/templates", headers=headers)).status_code == 403
    assert (await client.get(f"/api/templates?org_id={setup['a'].id}", headers=headers)).status_code == 200


async def test_current_describes_the_key(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen", "rcon"], org_ids=[setup["a"].id])
    resp = await client.get("/api/api-keys/current", headers=bearer(data["key"]))
    assert resp.status_code == 200
    body = resp.json()
    assert body["prefix"] == data["prefix"]
    assert body["scopes"] == ["lesen", "rcon"]
    assert body["orgs"] == [{"id": setup["a"].id, "name": "OrgA"}]
    assert body["user"]["username"] == "alice"
    # Ohne Schlüssel (normale Sitzung) gibt es hier nichts.
    assert (await client.get("/api/api-keys/current", headers=session_headers(setup["user"]))).status_code == 400


async def test_last_used_is_recorded(client, db, setup):
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    await client.get(f"/api/orgs/{setup['a'].id}/servers", headers=bearer(data["key"]))
    await new_snapshot(db)
    row = await db.get(ApiKey, data["id"])
    assert row.last_used_at is not None


# ---------------------------------------------------------------------------
# Log-Ende per REST (Schlüssel können keine WebSockets)
# ---------------------------------------------------------------------------


async def test_logs_endpoint_returns_tail(client, setup, monkeypatch):
    gesehen = {}

    def fake_logs(container_id, tail=200, **kw):
        gesehen.update(container_id=container_id, tail=tail)
        return "2026-10-29T10:00:00Z [Server] Done\n"

    monkeypatch.setattr("app.api.containers.get_container_logs", fake_logs)
    data = await create_key(client, setup["user"], scopes=["lesen"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/logs?tail=50"
    resp = await client.get(url, headers=bearer(data["key"]))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"logs": "2026-10-29T10:00:00Z [Server] Done\n", "tail": 50}
    assert gesehen == {"container_id": "c0ffee", "tail": 50}

    resp = await client.get(url.replace("tail=50", "tail=999999"), headers=bearer(data["key"]))
    assert resp.status_code == 422


async def test_logs_endpoint_needs_logs_permission(client, db, setup, monkeypatch):
    monkeypatch.setattr("app.api.containers.get_container_logs", lambda cid, tail=200, **kw: "geheim")
    gast = await make_user(db, "gast")
    await add_member(db, gast, setup["a"], "guest")  # Gast: nur server.view
    url = f"/api/orgs/{setup['a'].id}/servers/{setup['s1'].id}/logs"
    resp = await client.get(url, headers=session_headers(gast))
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Scope `backup`: auflisten, Kontingent, erstellen — nie wiederherstellen/löschen
# ---------------------------------------------------------------------------


def _backup_url(setup, server="s1", suffix=""):
    return f"/api/orgs/{setup['a'].id}/servers/{setup[server].id}/backups{suffix}"


async def test_backup_scope_listet_und_erstellt(client, db, setup, monkeypatch):
    aufrufe = []

    def falsches_backup(container_id, backup_path, filename, base_url=None):
        aufrufe.append(container_id)
        return {"success": True, "size_bytes": 1}

    monkeypatch.setattr("app.api.backups._create_backup_sync", falsches_backup)
    data = await create_key(client, setup["user"], scopes=["lesen", "backup"], org_ids=[setup["a"].id])
    kopf = bearer(data["key"])

    resp = await client.get(_backup_url(setup), headers=kopf)
    assert resp.status_code == 200, resp.text
    assert resp.json() == []

    resp = await client.post(_backup_url(setup), headers=kopf)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "running"

    await new_snapshot(db)
    eintrag = (await db.execute(select(ActivityLog).where(ActivityLog.action == "backup.create"))).scalar_one()
    assert json.loads(eintrag.details)["api_key"] == data["prefix"]


async def test_backup_scope_quota(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen", "backup"], org_ids=[setup["a"].id])
    resp = await client.get(_backup_url(setup, suffix="/quota"), headers=bearer(data["key"]))
    assert resp.status_code == 200, resp.text
    assert {"used_bytes", "limit_bytes", "unlimited"} <= set(resp.json())


async def test_restore_mit_schluessel_verboten(client, setup):
    data = await create_key(
        client, setup["user"], scopes=["lesen", "aktionen", "backup"], org_ids=[setup["a"].id]
    )
    resp = await client.post(_backup_url(setup, suffix="/1/restore"), headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "nicht freigegeben" in message(resp)


async def test_loeschen_mit_schluessel_verboten(client, setup):
    data = await create_key(
        client, setup["user"], scopes=["lesen", "aktionen", "backup"], org_ids=[setup["a"].id]
    )
    resp = await client.delete(_backup_url(setup, suffix="/1"), headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "gelöscht" in message(resp)


async def test_ohne_backup_scope_403(client, setup, monkeypatch):
    aufrufe = []
    monkeypatch.setattr(
        "app.api.backups._create_backup_sync", lambda *a: aufrufe.append(a) or {"success": True, "size_bytes": 1}
    )
    data = await create_key(client, setup["user"], scopes=["lesen", "aktionen"], org_ids=[setup["a"].id])
    kopf = bearer(data["key"])
    for methode, suffix in (("GET", ""), ("GET", "/quota"), ("POST", "")):
        resp = await client.request(methode, _backup_url(setup, suffix=suffix), headers=kopf)
        assert resp.status_code == 403, (methode, suffix)
        assert "Scope 'backup'" in message(resp)
    assert aufrufe == []


async def test_backup_fremde_org_403(client, setup):
    data = await create_key(client, setup["user"], scopes=["lesen", "backup"], org_ids=[setup["a"].id])
    url = f"/api/orgs/{setup['b'].id}/servers/{setup['sb'].id}/backups"
    resp = await client.get(url, headers=bearer(data["key"]))
    assert resp.status_code == 403
    assert "Organisation" in message(resp)


# ---------------------------------------------------------------------------
# Hilfslogik
# ---------------------------------------------------------------------------


def test_scope_permissions_never_contain_delete():
    from app.services.api_keys import NEVER_GRANTED, SCOPE_PERMISSIONS

    alle = set().union(*SCOPE_PERMISSIONS.values())
    assert "server.delete" in NEVER_GRANTED
    assert not alle & NEVER_GRANTED
    assert set(SCOPE_PERMISSIONS) == {"lesen", "aktionen", "erstellen", "rcon", "backup"}


def test_allowlisted_endpoints_have_no_delete_route():
    from app.main import app as fastapi_app
    from app.services.api_keys import allowed_scope

    freigegeben = [
        (sorted(r.methods), r.path)
        for r in fastapi_app.routes
        if getattr(r, "endpoint", None) is not None and allowed_scope(r.endpoint) is not None
    ]
    assert freigegeben, "keine Endpunkte für API-Schlüssel freigegeben"
    assert not [p for methods, p in freigegeben if "DELETE" in methods]


# ---------------------------------------------------------------------------
# Zweite Schicht: resolve_permissions beschneidet unabhängig von der Allowlist
# ---------------------------------------------------------------------------


def _context(org_id: int, *scopes: str):
    from app.services.api_keys import ApiKeyContext

    return ApiKeyContext(key_id=1, prefix="nxp_test0000", scopes=frozenset(scopes), org_ids=frozenset({org_id}))


async def test_resolve_permissions_cuts_super_admin_to_scopes(db, setup):
    from app.core.permissions import resolve_permissions

    admin = await make_user(db, "root", global_role="super_admin")
    admin.api_key_context = _context(setup["a"].id, "aktionen")
    perms = await resolve_permissions(db, admin, 0)  # Aufrufer übergeben für Super-Admins oft 0
    assert perms.has("server.restart") and perms.has("server.edit")
    assert not perms.has("server.delete")
    assert not perms.has("server.view")
    assert not perms.has("org.settings")
    assert not perms.is_super_admin and not perms.is_owner


async def test_resolve_permissions_intersects_with_role(db, setup):
    from app.core.permissions import resolve_permissions

    viewer = await make_user(db, "viewer")
    await add_member(db, viewer, setup["a"], "viewer")  # server.view, server.logs, mod.view, member.view
    viewer.api_key_context = _context(setup["a"].id, "lesen", "aktionen", "rcon")
    perms = await resolve_permissions(db, viewer, setup["a"].id)
    assert perms.permissions == frozenset({"server.view", "server.logs"})

    owner = setup["user"]
    owner.api_key_context = _context(setup["a"].id, "lesen")
    perms = await resolve_permissions(db, owner, setup["a"].id)  # Owner hat "*"
    assert perms.permissions == frozenset({"server.view", "server.logs", "template.view", "org.settings.view"})
    assert not perms.has("server.delete")


def test_never_granted_wins_over_scope_definitions(monkeypatch):
    from app.services import api_keys

    monkeypatch.setitem(api_keys.SCOPE_PERMISSIONS, "lesen", frozenset({"server.view", "server.delete"}))
    assert _context(1, "lesen").allowed_permissions() == frozenset({"server.view"})


def test_websockets_do_not_accept_api_keys():
    """Logs/Konsole per WebSocket bleiben Sitzungen vorbehalten (JWT)."""
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from app.main import app as fastapi_app

    for pfad in ("/ws/logs/c0ffee", "/ws/console/c0ffee"):
        with pytest.raises(WebSocketDisconnect) as exc:
            with TestClient(fastapi_app).websocket_connect(pfad, subprotocols=["nexus.token.nxp_" + "a" * 40, "nexus"]):
                pass
        assert exc.value.code == 4001
