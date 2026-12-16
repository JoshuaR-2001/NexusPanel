"""S1: Panel-Domain lässt sich nicht per Server-Subdomain übernehmen."""

from pathlib import Path

import yaml

from app.core.config import settings
from app.services import runner
from app.services.traefik import generate_labels, validate_subdomain
from tests.conftest import add_member, make_org, make_server, make_user, session_headers


def test_panel_and_ntfy_subdomains_are_reserved(monkeypatch):
    monkeypatch.setattr(settings, "nexus_domain", "nexus.example.com")
    monkeypatch.setattr(settings, "ntfy_public_domain", "ntfy.example.com")
    for eingabe in ("nexus", "NEXUS ", "nexus.example.com", "ntfy"):
        assert validate_subdomain(eingabe) is None
    assert validate_subdomain("meinserver") == "meinserver.example.com"


def test_configured_reserved_list(monkeypatch):
    monkeypatch.setattr(settings, "reserved_subdomains", "grafana, Auth ,,")
    assert validate_subdomain("grafana") is None and validate_subdomain("auth") is None


def test_panel_outside_base_domain_reserves_nothing(monkeypatch):
    monkeypatch.setattr(settings, "nexus_domain", "nexus.other.org")
    monkeypatch.setattr(settings, "ntfy_public_domain", "")
    assert validate_subdomain("nexus") == "nexus.example.com"


def test_http_labels_have_fixed_low_priority_and_resolver(monkeypatch):
    monkeypatch.setattr(settings, "traefik_certresolver", "le")
    labels = generate_labels("Mein Server", "web.example.com", 8080, routing="http")
    prio = [v for k, v in labels.items() if k.endswith(".priority")]
    assert prio == ["1"]
    assert [v for k, v in labels.items() if k.endswith(".tls.certresolver")] == ["le"]


def test_runner_labels_have_fixed_low_priority(monkeypatch):
    monkeypatch.setattr(settings, "traefik_certresolver", "le")
    labels = runner.build_traefik_labels(server_id=5, domain="abc123.svc.example.com", webhook_port=8000)
    assert labels["traefik.http.routers.runner-5.priority"] == "1"
    assert labels["traefik.http.routers.runner-5.tls.certresolver"] == "le"


def test_reserved_domain_gets_no_routing(monkeypatch):
    monkeypatch.setattr(settings, "nexus_domain", "nexus.example.com")
    for routing in ("http", "tcp"):
        labels = generate_labels("x", "nexus.example.com", 8080, routing=routing)
        assert not any(k.endswith(".rule") or k.startswith("mc-router.") for k in labels)
    assert runner.build_traefik_labels(1, "nexus.example.com", 8000).get("traefik.enable") == "false"


async def test_update_and_check_reject_panel_subdomain(client, db, monkeypatch):
    monkeypatch.setattr(settings, "nexus_domain", "nexus.example.com")
    owner = await make_user(db, "besitzer")
    org = await make_org(db, "Orga")
    await add_member(db, owner, org, "owner")
    server = await make_server(db, org, "srv1")
    headers = session_headers(owner)

    resp = await client.put(f"/api/orgs/{org.id}/servers/{server.id}", json={"domain": "nexus"}, headers=headers)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_DOMAIN"

    resp = await client.get(
        f"/api/orgs/{org.id}/servers/check-subdomain", params={"subdomain": "nexus"}, headers=headers
    )
    assert resp.status_code == 200
    assert resp.json()["available"] is False


def test_compose_panel_router_priorities():
    pfad = Path(__file__).resolve().parent.parent.parent / "docker-compose.yml"
    compose = yaml.safe_load(pfad.read_text(encoding="utf-8"))

    def prio(dienst: str, router: str) -> int:
        for label in compose["services"][dienst]["labels"]:
            if label.startswith(f"traefik.http.routers.{router}.priority="):
                return int(label.split("=", 1)[1])
        raise AssertionError(f"keine Priorität für {router}")

    assert prio("backend", "nexus-api") > prio("frontend", "nexus") >= 1000
