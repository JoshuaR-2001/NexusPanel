"""Spiele, die ihren Port selbst melden: Der Container lauscht auf dem Host-Port.

Seit N4 kommen Host-Ports nur noch aus 25565–30000. Ohne match_host_env meldet ein
neuer Server weiter seinen Standard-Port (Steam, Factorio-Serverliste), unter dem er
von außen nicht erreichbar ist. Die Variablennamen stammen aus den Startskripten der
Images (factoriotools/factorio, thijsvanloef/palworld-server-docker,
renegademaster/zomboid-dedicated-server, lloesche/valheim-server).
"""

import subprocess

import pytest

from app.api import palworld
from app.services.templates import load_all_templates
from app.services.traefik import allocate_ports, build_container_config

# slug -> {Template-Port: Variable, die den Port im Container setzt}
ERWARTET = {
    "factorio": {"34197/udp": "PORT"},
    "palworld": {"8211/udp": "PORT", "27015/udp": "QUERY_PORT"},
    "project_zomboid": {"16261/udp": "DEFAULT_PORT", "16262/udp": "UDP_PORT"},
    "valheim": {"2456/udp": "SERVER_PORT", "2457/udp": "NEXUS_QUERY_PORT"},
}


def _config(tpl, allocated):
    return build_container_config(tpl, "s1-x", None, None, 1, 1024, allocated_ports=allocated)


@pytest.mark.parametrize("slug", ERWARTET)
def test_neuer_server_lauscht_auf_seinem_host_port(slug):
    tpl = load_all_templates()[slug]
    allocated = allocate_ports(tpl, set())
    cfg = _config(tpl, allocated)
    for key, env_name in ERWARTET[slug].items():
        host = allocated[key]
        assert 25565 <= host <= 30000
        assert cfg["ports"][f"{host}/udp"] == host  # host:P -> container:P
        assert cfg["environment"][env_name] == str(host)
        if host != int(key.split("/")[0]):
            assert key not in cfg["ports"]


@pytest.mark.parametrize("slug", ERWARTET)
def test_bestand_behaelt_seine_ports(slug):
    """Vor N4 angelegt (Host-Port = Template-Port): „Neu erstellen“ ändert nichts."""
    tpl = load_all_templates()[slug]
    alt = {f"{p['container']}/{p['protocol']}": p["container"] for p in tpl["ports"]}
    cfg = _config(tpl, dict(alt))
    assert cfg["ports"] == alt
    for key, env_name in ERWARTET[slug].items():
        assert cfg["environment"][env_name] == key.split("/")[0]


def test_satisfactory_spielport_ist_eine_nummer_fuer_udp_und_tcp():
    """run.sh des Images: `-Port="$SERVERGAMEPORT" -ReliablePort="$SERVERMESSAGINGPORT"
    -ExternalReliablePort="$SERVERMESSAGINGPORT"` — ein Spielport für UDP und TCP."""
    tpl = load_all_templates()["satisfactory"]
    allocated = allocate_ports(tpl, set())
    spiel, messaging = allocated["7777/udp"], allocated["8888/tcp"]
    assert allocated["7777/tcp"] == spiel and 25565 <= spiel <= 30000 and 25565 <= messaging <= 30000
    cfg = _config(tpl, allocated)
    assert cfg["ports"] == {f"{spiel}/udp": spiel, f"{spiel}/tcp": spiel, f"{messaging}/tcp": messaging}
    assert cfg["environment"]["SERVERGAMEPORT"] == str(spiel)
    assert cfg["environment"]["SERVERMESSAGINGPORT"] == str(messaging)
    # Vor N4 angelegt (7777/7777/8888): „Neu erstellen“ ändert nichts.
    alt = {"7777/udp": 7777, "7777/tcp": 7777, "8888/tcp": 8888}
    cfg = _config(tpl, dict(alt))
    assert cfg["ports"] == alt
    assert (cfg["environment"]["SERVERGAMEPORT"], cfg["environment"]["SERVERMESSAGINGPORT"]) == ("7777", "8888")


def _valheim_start(server_port, query_port):
    script = load_all_templates()["valheim"]["command_template"]
    env = {"PATH": "/usr/bin:/bin", "SERVER_PORT": server_port, "NEXUS_QUERY_PORT": query_port}
    # Das Bootstrap des Images fehlt hier — das Script endet danach mit Exit 1.
    return subprocess.run(["/bin/sh", "-c", script], env=env, capture_output=True, text=True, timeout=20).stderr


def test_valheim_query_port_folgt_dem_spielport():
    """Valheim rechnet Spielport+1: auf einem freien Node passen die Nummern, sonst warnt das Script."""
    allocated = allocate_ports(load_all_templates()["valheim"], set())
    assert allocated["2457/udp"] == allocated["2456/udp"] + 1
    assert "WARNUNG: Spielport" not in _valheim_start("25565", "25566")
    assert "WARNUNG: Spielport 25566, veroeffentlichter Query-Port 25568" in _valheim_start("25566", "25568")


def test_palworld_public_port_folgt_dem_spielport(monkeypatch):
    """Die Community-Liste nennt PublicPort aus der INI — das Panel schreibt sie selbst."""

    class _Container:
        attrs = {"Config": {"Env": ["PORT=25570", "RCON_PORT=25575"]}}

    class _Client:
        class containers:  # noqa: N801
            get = staticmethod(lambda _id: _Container())

        def close(self):
            pass

    geschrieben = []
    monkeypatch.setattr(palworld, "get_docker_client", lambda _url=None: _Client())
    monkeypatch.setattr(palworld, "_read_ini", lambda _c: None)
    monkeypatch.setattr(palworld, "_write_ini", lambda _c, text: geschrieben.append(text))

    assert palworld.write_ini_from_config_by_id("x", None) is True
    assert "PublicPort=25570" in geschrieben[0]
    assert "RCONPort=25575" in geschrieben[0]
