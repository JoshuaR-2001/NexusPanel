"""I7: IPv6-Adressen zählen für Login-Sperre und Rate-Limit als /64-Netz.

Ein IPv6-Anschluss hat typischerweise ein ganzes /64. Je Adresse gezählt, hätte
ein Angreifer 2^64 frische Schlüssel — Sperren und Rate-Limit liefen ins Leere.
"""

from starlette.requests import Request

from app.core.ip_key import ip_key
from app.middleware.rate_limit import _client_key, get_rate_limit_status


def test_ip_key_groups_ipv6_by_64_and_leaves_ipv4_alone():
    assert ip_key("203.0.113.7") == "203.0.113.7"
    assert ip_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == "2001:db8:1:2::/64"
    assert ip_key("2001:db8:1:2::1") == ip_key("2001:db8:1:2:ffff::9")
    assert ip_key("2001:db8:1:3::1") != ip_key("2001:db8:1:2::1")
    # IPv4 über einen Dual-Stack-Socket zählt als die IPv4-Adresse — nicht als „::/64“,
    # das sich sonst alle IPv4-Clients teilten.
    assert ip_key("::ffff:203.0.113.7") == "203.0.113.7"
    # Keine IP-Adresse (z. B. ohne Client-Angabe): unverändert.
    assert ip_key("unknown") == "unknown"


def _anfrage(client_ip: str) -> Request:
    """Request hinter einem Proxy (trusted_proxy_hops = 1: der rechte XFF-Eintrag gilt)."""
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": [(b"x-forwarded-for", client_ip.encode())],
            "client": ("172.19.0.1", 4711),
        }
    )


def test_rate_limit_key_groups_ipv6_by_64():
    assert _client_key(_anfrage("2001:db8:1:2::1")) == "ip:2001:db8:1:2::/64"
    assert _client_key(_anfrage("2001:db8:1:2:dead:beef::7")) == "ip:2001:db8:1:2::/64"
    assert _client_key(_anfrage("203.0.113.7")) == "ip:203.0.113.7"


def test_rate_limit_status_by_ip_string_uses_the_same_key(monkeypatch):
    """Die Debug-Abfrage per IP-Zeichenkette landet im selben Topf wie die Middleware."""
    from app.middleware import rate_limit

    monkeypatch.setattr(rate_limit, "rate_limit_store", rate_limit.RateLimitStore())
    schluessel = f"/api/auth/login:w:{_client_key(_anfrage('2001:db8:1:2::1'))}"
    assert rate_limit.rate_limit_store.check(schluessel, 10, 60)

    status = get_rate_limit_status("2001:db8:1:2::42", "/api/auth/login", "POST")
    assert (status["max_requests"], status["remaining"]) == (10, 9)
