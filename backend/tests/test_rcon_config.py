"""Auflösung des Befehlskanals (services/rcon_config.py)."""

from types import SimpleNamespace

from app.services.rcon_config import declares_rcon, resolve_rcon


def _server(**game_config):
    return SimpleNamespace(game_config=game_config)


def test_template_without_rcon_has_no_command_channel():
    """SE/Valheim/Satisfactory: kein rcon-Abschnitt → Spielerliste aus dem Log,
    auch wenn in game_config (Altbestand) ein erzeugtes Passwort steht."""
    template = {"environment": {"SERVER_NAME": "x"}, "player_list": {"method": "log_parse"}}
    assert not declares_rcon(template)
    assert not resolve_rcon(template, _server(RCON_PASSWORD="erzeugt")).available


def test_template_with_rcon_section_is_available():
    template = {"rcon": {"port": 25575, "password_env": "RCON_PASSWORD"}}
    assert declares_rcon(template)
    rcon = resolve_rcon(template, _server(RCON_PASSWORD="geheim"))
    assert rcon.available and rcon.password == "geheim"
    assert not resolve_rcon(template, _server()).available  # Source-RCON ohne Passwort


def test_legacy_template_with_password_in_environment():
    template = {"environment": {"RCON_PASSWORD": "alt"}}
    assert declares_rcon(template)
    assert resolve_rcon(template, _server()).available


def test_stdin_protocol_needs_no_password():
    assert resolve_rcon({"rcon": {"protocol": "stdin"}}, _server()).available


async def test_effective_template_has_config_fields_and_tab_player_pattern(db):
    """Org-Template aus Builder/Import: Felder für den Konfig-Tab, Spielermuster aus dem Spieler-Tab."""
    from app.models.org_template import OrgTemplate
    from app.services.templates import get_effective_template
    from tests.conftest import make_org

    org = await make_org(db, "Vorlagen")
    db.add(OrgTemplate(
        org_id=org.id, slug="eigenes_spiel", name="Eigenes Spiel", image="img", visibility="private",
        config_fields=[{"key": "SERVER_NAME", "label": "Name", "type": "text"}],
        tabs=[{"key": "players", "label": "Spieler", "type": "builtin:players",
               "config": {"method": "log_parse", "pattern": "joined: (?P<name>.+)"}}],
    ))
    await db.commit()
    tpl = await get_effective_template(db, "eigenes_spiel", org.id)
    assert [f["key"] for f in tpl["config_fields"]] == ["SERVER_NAME"]
    assert tpl["player_list"]["pattern"] == "joined: (?P<name>.+)"


def test_config_save_keeps_keys_the_form_does_not_know():
    """Speichern im Konfig-Tab darf von Hand gesetzte Schlüssel nicht löschen."""
    from app.services.mods import merge_game_config

    alt = {"MAX_PLAYERS": "20", "PAPER_BUILD": "218", "DATAPACKS": "/data/x.zip", "RCON_PASSWORD": "geheim", "ALT_FELD": "1"}
    neu = {"MAX_PLAYERS": "187"}
    felder = {"MAX_PLAYERS", "ALT_FELD"}
    assert merge_game_config(alt, neu, felder) == {
        "MAX_PLAYERS": "187", "PAPER_BUILD": "218", "DATAPACKS": "/data/x.zip", "RCON_PASSWORD": "geheim",
    }
    # Ohne Feldliste (Altaufrufer) bleibt es beim Ersetzen.
    assert merge_game_config(alt, neu) == {"MAX_PLAYERS": "187"}


def test_removed_port_fields_are_not_kept():
    from app.services.mods import merge_game_config

    alt = {"RCON_PORT": "25580", "SERVER_PORT": "25570", "SERVER_IP": "1.2.3.4", "PAPER_BUILD": "218"}
    assert merge_game_config(alt, {"MOTD": "x"}, {"MOTD"}) == {"MOTD": "x", "PAPER_BUILD": "218"}


async def test_rcon_connection_reset_is_an_rcon_error():
    """srcds setzt die Verbindung zurück, solange kein rcon_password gilt — kein HTTP 500."""
    import asyncio

    import pytest

    from app.services.rcon import RconError, execute_rcon_command

    async def handle(reader, writer):
        await reader.read(64)
        writer.transport.abort()  # RST

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        with pytest.raises(RconError):
            await execute_rcon_command("127.0.0.1", port, "pw", "status")
    finally:
        server.close()
        await server.wait_closed()


async def test_stop_command_is_sent_before_docker_stop(db, monkeypatch):
    """Template mit rcon.stop_command: Der Befehl geht vor dem Docker-Stopp raus."""
    from types import SimpleNamespace

    from app.services import graceful_stop

    gesendet = []

    async def template(_db, _slug, _org):
        return {"rcon": {"port": 27015, "stop_command": "quit"}}

    async def execute(target, command):
        gesendet.append(command)
        raise ConnectionResetError  # Server schließt beim Beenden die Verbindung

    async def kurz(_s):
        await echtes_sleep(0)

    echtes_sleep = graceful_stop.asyncio.sleep
    monkeypatch.setattr(graceful_stop, "get_effective_template", template)
    monkeypatch.setattr(graceful_stop, "execute_command", execute)
    monkeypatch.setattr(graceful_stop.asyncio, "sleep", kurz)
    monkeypatch.setattr("app.services.rcon_config.RconSettings.target_for", lambda self, server: object())
    server = SimpleNamespace(id=1, container_id="c1", status="running", template_name="x", org_id=1,
                             node_id=None, game_config={"RCON_PASSWORD": "pw"})
    assert await graceful_stop.send_stop_command(db, server) is True
    assert gesendet == ["quit"]

    # Ohne stop_command passiert nichts.
    async def ohne(_db, _slug, _org):
        return {"rcon": {"port": 27015}}

    monkeypatch.setattr(graceful_stop, "get_effective_template", ohne)
    assert await graceful_stop.send_stop_command(db, server) is False
    assert gesendet == ["quit"]
