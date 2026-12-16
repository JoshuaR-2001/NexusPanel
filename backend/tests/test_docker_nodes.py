"""Node-Auflösung des Docker-Clients und Container-Limits (services/docker.py)."""

import asyncio
import struct

import pytest

from app.core.config import settings
from app.services import docker as docker_service
from app.services import nodes as nodes_service
from app.services.rcon import RconError, open_socks5_connection


@pytest.fixture(autouse=True)
def _reset_cache():
    docker_service.set_local_node_id(None)
    docker_service._api_versions.clear()
    docker_service._rcon_names.clear()
    yield
    docker_service.set_local_node_id(None)
    docker_service._api_versions.clear()
    docker_service._rcon_names.clear()


async def test_docker_url_local_and_remote(db):
    local = await nodes_service.ensure_local_node(db)
    await db.commit()
    assert docker_service.docker_url(None) is None
    assert docker_service.docker_url(local.id) is None
    remote = docker_service.docker_url(local.id + 6)
    assert remote == f"tcp://{settings.wg_proxy_host}:{settings.wg_docker_port_base + local.id + 6}"


async def test_docker_url_finds_local_node_without_cache(db):
    local = await nodes_service.ensure_local_node(db)
    await db.commit()
    docker_service.set_local_node_id(None)  # wie nach einem Neustart ohne Lifespan
    assert docker_service.docker_url(local.id) is None


def test_clients_use_node_address(monkeypatch):
    gebaut = []

    class FakeClient:
        def __init__(self, base_url=None, timeout=None, version=None):
            gebaut.append((base_url, timeout))
            self.api = type("Api", (), {"api_version": "1.44"})()

        def close(self):
            pass

    monkeypatch.setattr(docker_service.docker, "DockerClient", FakeClient)
    monkeypatch.setattr(docker_service.docker, "from_env", lambda version=None: FakeClient("env"))

    with docker_service.docker_client():
        pass
    with docker_service.docker_client("tcp://wg:20003"):
        pass
    assert gebaut == [("env", None), ("tcp://wg:20003", docker_service.REMOTE_TIMEOUT)]


def test_api_version_wird_je_node_nur_einmal_ausgehandelt(monkeypatch):
    """docker-py fragt ohne feste Version bei jedem Client `/version` ab — nur beim ersten je Adresse."""
    versionen = {None: "1.47", "tcp://wg:20003": "1.43"}
    mitgegeben, abfragen = [], []

    class FakeClient:
        def __init__(self, base_url=None, timeout=None, version=None):
            mitgegeben.append((base_url, version))
            if version is None:  # wie docker-py: aushandeln = eine `/version`-Abfrage
                abfragen.append(base_url)
                version = versionen[base_url]
            self.api = type("Api", (), {"api_version": version})()

        def close(self):
            pass

    monkeypatch.setattr(docker_service.docker, "DockerClient", FakeClient)
    monkeypatch.setattr(docker_service.docker, "from_env", lambda version=None: FakeClient(None, version=version))

    for _ in range(3):
        for url in (None, "tcp://wg:20003"):
            with docker_service.docker_client(url):
                pass
    docker_service.get_docker_client().close()

    assert abfragen == [None, "tcp://wg:20003"]
    # Jeder Node behält seine eigene Version.
    assert mitgegeben[2:] == [(None, "1.47"), ("tcp://wg:20003", "1.43")] * 2 + [(None, "1.47")]


def test_create_container_sets_effective_cpu_limit(monkeypatch):
    """`cpu_count` wirkt unter Linux nicht — es muss `nano_cpus` ankommen."""
    kwargs_seen = {}

    class Images:
        def get(self, image):
            return object()

    class Containers:
        def create(self, **kwargs):
            kwargs_seen.update(kwargs)
            return type("C", (), {"id": "abc123"})()

    class FakeClient:
        images = Images()
        containers = Containers()

        def close(self):
            pass

    monkeypatch.setattr(docker_service, "_make_client", lambda base_url: FakeClient())
    cid = docker_service.create_container(
        {"image": "x", "name": "n", "cpu_count": 2, "mem_limit": "1g"}, base_url="tcp://wg:20002"
    )
    assert cid == "abc123"
    assert kwargs_seen["nano_cpus"] == 2_000_000_000
    assert "cpu_count" not in kwargs_seen
    assert kwargs_seen["cap_drop"] == ["ALL"]


async def _socks_server(reply_code: int):
    gesehen = {}

    async def handle(reader, writer):
        assert await reader.readexactly(3) == b"\x05\x01\x00"
        writer.write(b"\x05\x00")
        req = await reader.readexactly(10)
        gesehen["ziel"] = (".".join(str(b) for b in req[4:8]), struct.unpack(">H", req[8:10])[0])
        writer.write(b"\x05" + bytes([reply_code]) + b"\x00\x01" + b"\x00" * 6)
        await writer.drain()
        if reply_code == 0:
            writer.write(await reader.readexactly(4))  # Echo
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], gesehen


async def test_socks5_connect_roundtrip():
    server, port, gesehen = await _socks_server(0)
    async with server:
        reader, writer = await open_socks5_connection("127.0.0.1", port, "10.78.3.5", 25575)
        writer.write(b"ping")
        await writer.drain()
        assert await reader.readexactly(4) == b"ping"
        writer.close()
    assert gesehen["ziel"] == ("10.78.3.5", 25575)


async def test_socks5_refused_and_hostname_rejected():
    server, port, _ = await _socks_server(5)
    async with server:
        with pytest.raises(RconError):
            await open_socks5_connection("127.0.0.1", port, "10.78.3.5", 25575)
    with pytest.raises(ValueError):
        await open_socks5_connection("127.0.0.1", 1, "evil.example.com", 80)


def _client_with_ip(ip):
    class C:
        name = "nexus-s1-x"
        attrs = {"NetworkSettings": {"Networks": {"proxy_network": {"IPAddress": ip}}}}

    class Containers:
        def get(self, cid):
            return C()

    class Client:
        containers = Containers()

        def close(self):
            pass

    return Client()


def test_rcon_endpoint_only_accepts_ip_from_the_nodes_own_subnet(monkeypatch):
    docker_service.set_local_node_id(1)
    monkeypatch.setattr(docker_service, "_make_client", lambda url: _client_with_ip("10.78.3.17"))
    host, url, proxy = docker_service.rcon_endpoint("abc", 3)
    assert host == "10.78.3.17" and url.endswith(str(settings.wg_docker_port_base + 3))
    assert proxy == (settings.wg_proxy_host, settings.wg_socks_port)

    # Node 3 meldet eine Adresse aus dem Netz von Node 4 bzw. dem Panel-Netz
    for fremd in ("10.78.4.17", "172.18.0.5", "10.77.0.1", ""):
        monkeypatch.setattr(docker_service, "_make_client", lambda url, ip=fremd: _client_with_ip(ip))
        with pytest.raises(RuntimeError):
            docker_service.rcon_endpoint("abc", 3)

    # Lokal bleibt es beim Container-Namen, ohne Proxy
    assert docker_service.rcon_endpoint("abc", 1) == ("nexus-s1-x", None, None)


def test_rcon_endpoint_merkt_lokalen_namen_je_container_id(monkeypatch):
    docker_service.set_local_node_id(1)
    clients = []
    monkeypatch.setattr(docker_service, "_make_client", lambda url: clients.append(url) or _client_with_ip("10.78.3.17"))

    assert docker_service.rcon_endpoint("abc", 1) == ("nexus-s1-x", None, None)
    assert docker_service.rcon_endpoint("abc", 1) == ("nexus-s1-x", None, None)
    assert len(clients) == 1  # zweiter Takt ohne Client und inspect
    docker_service.rcon_endpoint("neu", 1)  # neu erstellter Container = neue ID → fragt wieder
    assert len(clients) == 2

    # Entfernt: IP kann sich bei jedem Start ändern → jedes Mal fragen
    docker_service.rcon_endpoint("abc", 3)
    docker_service.rcon_endpoint("abc", 3)
    assert len(clients) == 4


def test_rcon_endpoint_merkt_fehlschlag_nicht(monkeypatch):
    docker_service.set_local_node_id(1)

    class Kaputt:
        class containers:
            @staticmethod
            def get(cid):
                raise RuntimeError("weg")

        def close(self):
            pass

    monkeypatch.setattr(docker_service, "_make_client", lambda url: Kaputt())
    assert docker_service.rcon_endpoint("abcdef1234567890", 1) == ("abcdef123456", None, None)
    monkeypatch.setattr(docker_service, "_make_client", lambda url: _client_with_ip("10.78.3.17"))
    assert docker_service.rcon_endpoint("abcdef1234567890", 1) == ("nexus-s1-x", None, None)


def _fake_stats_client(monkeypatch, *, nano_cpus=0):
    """Container, der 1,5 von 20 Host-Kernen nutzt; 3000 MB belegt, davon 1000 MB Dateicache."""

    class FakeContainer:
        status = "running"
        attrs = {"HostConfig": {"NanoCpus": nano_cpus}}

        def stats(self, stream=False):
            return {
                "cpu_stats": {"cpu_usage": {"total_usage": 1_500}, "system_cpu_usage": 20_000, "online_cpus": 20},
                "precpu_stats": {"cpu_usage": {"total_usage": 0}, "system_cpu_usage": 0},
                "memory_stats": {"usage": 3000 * 1048576, "limit": 8192 * 1048576,
                                 "stats": {"inactive_file": 1000 * 1048576}},
            }

    class FakeClient:
        class containers:
            @staticmethod
            def get(_cid):
                return FakeContainer()

        api = type("Api", (), {"api_version": "1.44"})()

        def close(self):
            pass

    monkeypatch.setattr(docker_service.docker, "from_env", lambda version=None: FakeClient())


def test_stats_cpu_relative_to_assigned_cores(monkeypatch):
    """1,5 Kerne von 6 zugewiesenen sind 25 % — nicht 7,5 % (Anteil am 20-Kern-Host)."""
    _fake_stats_client(monkeypatch)
    stats = docker_service.get_container_stats("x", cpu_limit=6)
    assert stats["cpu_cores"] == 1.5
    assert stats["cpu_limit"] == 6
    assert stats["cpu_percent"] == 25.0
    # RAM wie `docker stats`: ohne freigebbaren Dateicache
    assert stats["memory_usage_mb"] == 2000.0
    assert stats["memory_limit_mb"] == 8192.0


def test_stats_cpu_limit_falls_back_to_docker_limit_then_host(monkeypatch):
    _fake_stats_client(monkeypatch, nano_cpus=3_000_000_000)
    assert docker_service.get_container_stats("x")["cpu_percent"] == 50.0
    _fake_stats_client(monkeypatch)
    assert docker_service.get_container_stats("x")["cpu_percent"] == 7.5


def test_einzelmessung_ohne_inspect_cpu_aus_voriger_messung(monkeypatch):
    """Eine Docker-Abfrage je Messung (`one_shot`); CPU aus dem Unterschied zur vorigen."""
    from docker.errors import NotFound

    abfragen = []
    proben = iter([(10_000, 1_000_000), (25_000, 1_020_000), (5_000, 1_040_000)])

    class FakeApi:
        def stats(self, cid, stream=True, one_shot=None):
            abfragen.append(("stats", stream, one_shot))
            if cid == "weg":
                raise NotFound("weg")
            if cid == "steht":  # So antwortet Docker für einen gestoppten Container.
                return {"cpu_stats": {"cpu_usage": {"total_usage": 0}}, "memory_stats": {}}
            container, system = next(proben)
            return {
                "cpu_stats": {"cpu_usage": {"total_usage": container}, "system_cpu_usage": system, "online_cpus": 20},
                "precpu_stats": {"cpu_usage": {"total_usage": 0}},
                "memory_stats": {"usage": 3000 * 1048576, "limit": 8192 * 1048576,
                                 "stats": {"inactive_file": 1000 * 1048576}},
            }

        def inspect_container(self, cid):
            abfragen.append(("inspect",))
            return {"HostConfig": {"NanoCpus": 3_000_000_000}}

        api_version = "1.44"

    class FakeClient:
        api = FakeApi()

        def close(self):
            pass

    monkeypatch.setattr(docker_service.docker, "from_env", lambda version=None: FakeClient())

    # Erste Messung: noch kein CPU-Wert, aber die Zähler für die nächste.
    werte, zaehler = docker_service.get_container_stats_once("x", cpu_limit=6)
    assert werte is None and zaehler == (10_000, 1_000_000)
    # 15.000 von 20.000 Host-Nanosekunden × 20 Kerne = 15 Kerne … von 6 zugewiesenen.
    werte, zaehler = docker_service.get_container_stats_once("x", cpu_limit=6, previous=zaehler)
    assert werte == {"cpu_percent": 250.0, "cpu_cores": 15.0, "cpu_limit": 6, "memory_usage_mb": 2000.0,
                     "memory_limit_mb": 8192.0, "status": "running"}
    assert abfragen == [("stats", False, True)] * 2  # kein inspect, keine Wartezeit
    # Container neu gestartet: Zähler kleiner als vorher — kein CPU-Wert statt eines negativen.
    werte, zaehler = docker_service.get_container_stats_once("x", cpu_limit=6, previous=zaehler)
    assert werte is None and zaehler == (5_000, 1_040_000)

    # Gestoppt oder verschwunden: wie get_container_stats lauter Nullen mit status error.
    for cid in ("steht", "weg"):
        werte, zaehler = docker_service.get_container_stats_once(cid, cpu_limit=6, previous=(1, 1))
        assert werte["status"] == "error" and werte["cpu_percent"] == 0 and zaehler is None

    # Ohne Limit in der DB: Docker-Limit des Containers, dafür einmal inspect.
    proben = iter([(0, 0), (1_000, 20_000)])
    _, zaehler = docker_service.get_container_stats_once("x", cpu_limit=0)
    werte, _ = docker_service.get_container_stats_once("x", cpu_limit=0, previous=zaehler)
    assert werte["cpu_limit"] == 3 and werte["cpu_percent"] == 33.33 and abfragen[-1] == ("inspect",)


def test_local_images_are_never_pulled(monkeypatch):
    """nexus/… löst als docker.io/nexus/… auf — ein Pull könnte ein fremdes Image holen."""
    from docker.errors import NotFound

    gezogen = []

    class Images:
        def get(self, image):
            raise NotFound("fehlt")

        def pull(self, image):
            gezogen.append(image)

    class FakeClient:
        images = Images()

        def close(self):
            pass

    monkeypatch.setattr(docker_service, "_make_client", lambda base_url: FakeClient())
    with pytest.raises(docker_service.ImageUnavailable):
        docker_service.ensure_image("nexus/space-engineers-ng:1.0")
    assert gezogen == []
    docker_service.ensure_image("itzg/minecraft-server:latest")
    assert gezogen == ["itzg/minecraft-server:latest"]
