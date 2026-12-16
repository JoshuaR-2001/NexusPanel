"""Regex-DoS über Template-Muster (parse_regex, join_pattern, leave_pattern).

`(a+)+$` war von der alten Textsuche nicht erkannt: sie fand nur `)+` direkt
gefolgt von einem zweiten Quantor. Gegen eine Zeile aus 30 „a“ und einem „b“
braucht so ein Muster Minuten — im Event-Loop, alle 5 s neu vom Live-Sampler.
"""

import time

import pytest

from app.services import log_parser, players_service, rcon_adapters
from app.services.log_parser import parse_players_from_logs, parse_rcon_player_list

BOESE = [
    r"(a+)+$",
    r"^(\w+\s?)*$",
    r"(x+x+)+y",
    r"((ab)*)*c",
    r"(?:a|aa)+b",      # überlappende Alternativen in einer Wiederholung
    r"(a*)+b",
    r"(.+?)*x",
]
GUT = [
    r"There are (\d+) of a max of (\d+) players online: (.*)",
    r"^#.*?\"([^\"]+)\"",
    r"  (.+) \(online\)",
    r"\[Server\].*?(\w+) joined the game",
    r"Join succeeded: (.+)",
    r"^-(.+)$",
    r"(?P<id>\d+)\s+(?P<name>\w+)",
]


@pytest.mark.parametrize("pattern", BOESE)
def test_verschachtelte_quantoren_werden_verworfen(pattern):
    assert log_parser._safe_compile(pattern) is None


@pytest.mark.parametrize("pattern", GUT)
def test_echte_template_muster_bleiben_erlaubt(pattern):
    assert log_parser._safe_compile(pattern) is not None


def test_angriff_blockiert_den_parser_nicht():
    zeile = "a" * 40 + "b"
    start = time.monotonic()
    assert parse_players_from_logs(zeile, r"(a+)+$") == []
    assert parse_rcon_player_list(zeile, r"(a+)+$") == []
    assert rcon_adapters.parse_response(zeile, r"(a+)+$") is None
    assert time.monotonic() - start < 1


def test_rcon_adapter_nutzt_dieselbe_pruefung():
    assert rcon_adapters.parse_response('#  1 "Alice"\n#  2 "Bob"', r'(?m)^#.*?"([^"]+)"') == ["Alice", "Bob"]


async def test_auswertung_laeuft_im_thread(monkeypatch):
    """Der Live-Sampler ruft fetch_players alle 5 s — das Regex darf den Event-Loop nicht halten."""
    import threading

    from app.models.server import Server

    haupt = threading.get_ident()
    gesehen = []

    def parser(response, regex):
        gesehen.append(threading.get_ident())
        return []

    monkeypatch.setattr(players_service, "parse_rcon_player_list", parser)
    monkeypatch.setattr(players_service, "_vorlage", _fake_vorlage)
    monkeypatch.setattr(players_service, "resolve_rcon", lambda template, server: _FakeRcon())

    async def execute(target, cmd):
        return "antwort"

    monkeypatch.setattr(players_service, "execute_command", execute)
    server = Server(id=1, org_id=1, name="s", template_name="x", container_id="c", status="running", node_id=None)
    assert await players_service.fetch_players(None, server) == []
    assert gesehen and gesehen[0] != haupt


async def _fake_vorlage(db, slug, org_id):
    return {"rcon": {"port": 1}, "player_list": {"command": "list", "parse_regex": "x(.)"}}


class _FakeRcon:
    available = True
    config = {"port": 1}
    list_format = None
    protocol = "source"

    def target_for(self, server):
        return None
