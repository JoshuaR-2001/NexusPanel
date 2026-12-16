"""X-Forwarded-For ist fälschbar, wenn ein Container das Backend direkt erreicht.

Spiel-Container hängen mit dem Backend im selben Traefik-Netz und erreichen
backend:8000 ohne Proxy. Mit einem selbstgesetzten X-Forwarded-For fiel das
IP-Limit weg, und jede beliebige IP ließ sich vom Login aussperren. Jetzt zählt
XFF nur, wenn Traefik die Anfrage mit dem geheimen Header gestempelt hat.
"""

import pytest
from starlette.requests import Request

from app.core.config import settings
from app.middleware.rate_limit import PROXY_HEADER, _client_ip


def _request(peer: str, **headers: str) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/api/auth/login", "headers": raw,
                    "client": (peer, 12345), "query_string": b"", "server": ("backend", 8000)})


@pytest.fixture
def geheim(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_secret", "s3cret")
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)


def test_container_kann_xff_nicht_mehr_faelschen(geheim):
    angreifer = _request("172.19.0.44", **{"X-Forwarded-For": "203.0.113.9"})
    assert _client_ip(angreifer) == "172.19.0.44"
    falsch = _request("172.19.0.44", **{"X-Forwarded-For": "203.0.113.9", PROXY_HEADER: "raten"})
    assert _client_ip(falsch) == "172.19.0.44"
    real_ip = _request("172.19.0.44", **{"X-Real-IP": "203.0.113.9"})
    assert _client_ip(real_ip) == "172.19.0.44"


def test_von_traefik_gestempelt_zaehlt_xff(geheim):
    echt = _request("172.19.0.2", **{"X-Forwarded-For": "198.51.100.7, 172.19.0.2", PROXY_HEADER: "s3cret"})
    assert _client_ip(echt) == "172.19.0.2"  # hops=1: letzter Eintrag ist der Client, den Traefik gesehen hat
    echt = _request("172.19.0.2", **{"X-Forwarded-For": "198.51.100.7", PROXY_HEADER: "s3cret"})
    assert _client_ip(echt) == "198.51.100.7"


def test_ohne_geheimnis_bleibt_altes_verhalten(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_secret", "")
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    assert _client_ip(_request("172.19.0.44", **{"X-Forwarded-For": "203.0.113.9"})) == "203.0.113.9"


def test_client_kann_den_stempel_nicht_selbst_setzen():
    """Der Compose-Stack lässt Traefik den Header überschreiben (customrequestheaders) —
    ein Client-Wert kommt nie durch. Hier nur: der Header steht in den Backend-Labels."""
    import pathlib

    compose = pathlib.Path(__file__).resolve().parents[2].joinpath("docker-compose.yml").read_text()
    assert f"customrequestheaders.{PROXY_HEADER}=${{TRUSTED_PROXY_SECRET" in compose
    assert "nexus-api.middlewares=nexus-api-compress,nexus-api-proxy" in compose
