"""Tests für den wg-Dienst — nur die Teile ohne Netzwerkrechte (Prüfung, SOCKS, API)."""

import asyncio
import base64
import json
import struct

import pytest

import nexus_wg as wg

KEY_A = base64.b64encode(b"a" * 32).decode()
KEY_B = base64.b64encode(b"b" * 32).decode()


@pytest.fixture(autouse=True)
def _lokale_netze(monkeypatch):
    import ipaddress
    monkeypatch.setattr(wg, "_local_networks", [ipaddress.IPv4Network("172.30.0.0/16")])


def peer(**over):
    base = {"node_id": 2, "public_key": KEY_A, "wg_ip": "10.77.0.2", "docker_subnet": "10.78.2.0/24",
            "docker_port": 2375, "forward_port": 20002}
    base.update(over)
    return base


def test_valid_peer_passes():
    assert wg.validate_peers([peer()]) == [peer()]


@pytest.mark.parametrize("over", [
    {"public_key": "kurz"},
    {"public_key": "; rm -rf /"},
    {"wg_ip": "10.77.0.1"},            # Adresse des Masters
    {"wg_ip": "192.168.1.5"},          # außerhalb des WG-Netzes
    {"wg_ip": "10.77.0.2; reboot"},
    {"docker_subnet": "0.0.0.0/0"},    # würde allen Verkehr in den Tunnel ziehen
    {"docker_subnet": "10.0.0.0/8"},
    {"docker_subnet": "8.8.8.0/24"},   # öffentlich
    {"docker_subnet": "10.77.0.0/24"},  # das WG-Netz selbst
    {"docker_subnet": "127.0.0.0/24"},  # „privat“ laut ipaddress, aber kein RFC 1918
    {"docker_subnet": "169.254.1.0/24"},
    {"docker_subnet": "172.30.5.0/24"},  # überschneidet sich mit einem lokalen Netz (siehe Fixture)
    {"forward_port": 22},
    {"forward_port": 8080},            # Port der Verwaltungs-API
    {"docker_port": 0},
])
def test_bad_peer_rejected(over):
    with pytest.raises(wg.Invalid):
        wg.validate_peers([peer(**over)])


def test_duplicates_and_overlaps_rejected():
    zweiter = peer(node_id=3, public_key=KEY_B, wg_ip="10.77.0.3", docker_subnet="10.78.3.0/24", forward_port=20003)
    assert len(wg.validate_peers([peer(), zweiter])) == 2
    for feld, wert in (("wg_ip", "10.77.0.2"), ("public_key", KEY_A), ("forward_port", 20002),
                       ("docker_subnet", "10.78.2.0/25")):
        with pytest.raises(wg.Invalid):
            wg.validate_peers([peer(), {**zweiter, feld: wert}])
    with pytest.raises(wg.Invalid):
        wg.validate_peers("kein array")


def test_socks_targets():
    peers = [peer()]
    assert wg.socks_target_allowed(peers, "10.78.2.17", 25575)   # Container im Node-Netz
    assert not wg.socks_target_allowed(peers, "10.77.0.2", 2375)  # Docker-API des Nodes: nie über SOCKS
    assert not wg.socks_target_allowed(peers, "10.77.0.1", 8080)  # Master
    assert not wg.socks_target_allowed(peers, "10.77.0.9", 22)    # unbekannter Peer
    assert not wg.socks_target_allowed(peers, "10.78.3.5", 25575)  # Netz eines nicht vorhandenen Nodes
    assert not wg.socks_target_allowed(peers, "172.18.0.2", 3306)  # internes Panel-Netz (MySQL)
    assert not wg.socks_target_allowed(peers, "mysql", 3306)
    assert not wg.socks_target_allowed(peers, "10.78.2.17", 0)
    assert not wg.socks_target_allowed([], "10.78.2.17", 25575)


async def test_api_requires_secret_and_validates(monkeypatch):
    monkeypatch.setattr(wg, "SECRET", "x" * 32)
    state = wg.State("PUB")
    angewendet = []

    async def fake_apply(peers, persist=True):
        angewendet.append(peers)

    monkeypatch.setattr(state, "apply", fake_apply)
    monkeypatch.setattr(wg, "wg_status", lambda key: {"public_key": key, "peers": {}})
    ok = {"x-nexus-secret": "x" * 32}

    assert (await wg.api_response(state, "GET", "/status", {}, b""))[0] == 401
    assert (await wg.api_response(state, "GET", "/status", {"x-nexus-secret": "falsch"}, b""))[0] == 401
    assert await wg.api_response(state, "GET", "/status", ok, b"") == (200, {"public_key": "PUB", "peers": {}})

    status, _ = await wg.api_response(state, "PUT", "/peers", ok, json.dumps({"peers": [peer(wg_ip="1.2.3.4")]}).encode())
    assert status == 400 and angewendet == []
    assert (await wg.api_response(state, "PUT", "/peers", ok, b"kein json"))[0] == 400
    status, body = await wg.api_response(state, "PUT", "/peers", ok, json.dumps({"peers": [peer()]}).encode())
    assert status == 200 and body["peers"] == 1 and angewendet == [[peer()]]
    assert (await wg.api_response(state, "DELETE", "/peers", ok, b""))[0] == 404

    monkeypatch.setattr(wg, "SECRET", "")           # ohne Geheimnis: nie offen
    assert (await wg.api_response(state, "GET", "/status", {"x-nexus-secret": ""}, b""))[0] == 401


async def test_socks_server_relays_only_allowed(monkeypatch):
    async def echo(r, w):
        w.write(await r.readexactly(4))
        await w.drain()
        w.close()

    ziel = await asyncio.start_server(echo, "127.0.0.1", 0)
    zielport = ziel.sockets[0].getsockname()[1]
    state = wg.State("PUB")
    state.peers = [peer()]
    # 127.0.0.1 als „erlaubt“ nur für diesen Test, um ohne Tunnel durchzureichen
    monkeypatch.setattr(wg, "socks_target_allowed", lambda peers, h, p: p == zielport)
    socks = await asyncio.start_server(lambda r, w: wg.handle_socks(state, r, w), "127.0.0.1", 0)
    sport = socks.sockets[0].getsockname()[1]

    async def connect(port):
        r, w = await asyncio.open_connection("127.0.0.1", sport)
        w.write(b"\x05\x01\x00")
        assert await r.readexactly(2) == b"\x05\x00"
        w.write(b"\x05\x01\x00\x01" + bytes([127, 0, 0, 1]) + struct.pack(">H", port))
        return r, w, (await r.readexactly(10))[1]

    async with ziel, socks:
        r, w, code = await connect(zielport)
        assert code == 0
        w.write(b"ping")
        assert await r.readexactly(4) == b"ping"
        w.close()
        _, w2, code2 = await connect(zielport + 1 if zielport < 65535 else zielport - 1)
        assert code2 == 2          # „nicht erlaubt“
        w2.close()


def test_pipe_keeps_one_way_streams_open(monkeypatch):
    """Ereignisstrom/Konsole: nur eine Richtung sendet. Die stille Richtung darf
    die Verbindung nicht nach IDLE_TIMEOUT schließen, solange die andere lebt."""
    import asyncio

    monkeypatch.setattr(wg, "IDLE_TIMEOUT", 0.05)

    class Writer:
        def __init__(self):
            self.data, self.closed = b"", False

        def write(self, d):
            self.data += d

        async def drain(self):
            pass

        def close(self):
            self.closed = True

    async def run():
        still, aktiv = asyncio.StreamReader(), asyncio.StreamReader()
        w_still, w_aktiv = Writer(), Writer()
        alive = [asyncio.get_running_loop().time()]
        t_still = asyncio.create_task(wg._pipe(still, w_still, alive))
        t_aktiv = asyncio.create_task(wg._pipe(aktiv, w_aktiv, alive))
        for _ in range(6):                      # 0,18 s Daten in EINE Richtung
            aktiv.feed_data(b"x")
            await asyncio.sleep(0.03)
        assert not t_still.done() and not w_still.closed
        await asyncio.sleep(0.15)               # jetzt wirklich Stille auf beiden Seiten
        assert t_still.done() and t_aktiv.done()
        assert w_aktiv.data == b"xxxxxx"

    asyncio.run(run())
