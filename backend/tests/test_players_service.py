"""Spielerliste: Befehl/Regex kommen aus dem Template (``player_list``), nicht pauschal ``list``."""

import pytest

from app.models.org_template import OrgTemplate
from app.services import players_service
from app.services.log_parser import parse_rcon_player_list
from app.services.players_service import list_settings
from app.services.templates import load_all_templates


def test_player_list_abschnitt_wird_benutzt():
    assert list_settings({"port": 1}, {"command": "status", "parse_regex": "x(.)"}) == ("status", "x(.)")


def test_rcon_abschnitt_hat_vorrang_und_standard_bleibt_list():
    assert list_settings({"list_command": "ShowPlayers"}, {"command": "status"})[0] == "ShowPlayers"
    command, regex = list_settings({}, {})
    assert command == "list" and "players online" in regex


def test_minecraft_java_fragt_vanilla_liste_ab():
    # EssentialsX ersetzt /list durch ein eigenes Format – nur minecraft:list liefert die Vanilla-Antwort.
    vorlage = load_all_templates()["minecraft_java"]
    command, regex = list_settings(vorlage.get("rcon") or {}, vorlage.get("player_list") or {})
    assert command == "minecraft:list"
    antwort = "There are 2 of a max of 187 players online: Alice, Bob"
    assert [p.name for p in parse_rcon_player_list(antwort, regex)] == ["Alice", "Bob"]


@pytest.fixture
def geladen(monkeypatch):
    """Zählt die DB-Auflösungen der Vorlage."""
    players_service._vorlagen.clear()
    aufrufe = []
    echt = players_service.get_effective_template

    async def zaehlend(db, slug, org_id):
        aufrufe.append(slug)
        return await echt(db, slug, org_id)

    monkeypatch.setattr(players_service, "get_effective_template", zaehlend)
    yield aufrufe
    players_service._vorlagen.clear()


async def test_vorlage_wird_gemerkt_und_nach_aenderung_neu_geladen(db, geladen):
    row = OrgTemplate(slug="spiel_x", name="X", image="x:1", rcon={"port": 1})
    db.add(row)
    await db.commit()

    assert (await players_service._vorlage(db, "spiel_x", None))["rcon"] == {"port": 1}
    assert (await players_service._vorlage(db, "spiel_x", None))["rcon"] == {"port": 1}
    assert len(geladen) == 1  # zweiter Takt ohne DB-Abfrage

    row.rcon = {"port": 2}
    await db.commit()  # Änderung an einer Vorlage leert den Speicher
    assert (await players_service._vorlage(db, "spiel_x", None))["rcon"] == {"port": 2}
    assert len(geladen) == 2


async def test_vorlage_laeuft_nach_ttl_ab(db, geladen):
    await players_service._vorlage(db, "minecraft_java", None)
    gemerkt, vorlage = players_service._vorlagen[("minecraft_java", None)]
    players_service._vorlagen[("minecraft_java", None)] = (gemerkt - players_service.VORLAGE_TTL_SECONDS - 1, vorlage)
    await players_service._vorlage(db, "minecraft_java", None)
    assert len(geladen) == 2
