"""Punkt 20: Mod-Suche und Versionslisten kurz merken, eine Verbindung je Anbieter."""

import asyncio

import pytest

from app.core.errors import ConflictError
from app.services import curseforge, modrinth_api
from app.services import mods as m

ZIEL = m.resolve_target("FABRIC")


@pytest.fixture(autouse=True)
def leerer_cache():
    m._anbieter_cache.clear()
    yield
    m._anbieter_cache.clear()


def _zaehler(monkeypatch, modul, name, ergebnis):
    aufrufe = []

    def fake(*args):
        aufrufe.append(args)
        if isinstance(ergebnis, Exception):
            raise ergebnis
        return ergebnis

    monkeypatch.setattr(modul, name, fake)
    return aufrufe


def test_suche_gleiche_anfrage_fragt_anbieter_einmal(monkeypatch):
    aufrufe = _zaehler(monkeypatch, modrinth_api, "search",
                       [{"project_id": "p1", "slug": "s", "title": "T"}])
    a = asyncio.run(m.search("modrinth", "sodium", ZIEL, "mod", "1.21.1"))
    b = asyncio.run(m.search("modrinth", "sodium", ZIEL, "mod", "1.21.1"))
    assert a == b and a[0]["project_id"] == "p1"
    assert len(aufrufe) == 1
    # Andere Suche, andere Spielversion, anderer Anbieter: eigener Abruf
    asyncio.run(m.search("modrinth", "lithium", ZIEL, "mod", "1.21.1"))
    asyncio.run(m.search("modrinth", "sodium", ZIEL, "mod", "1.20.1"))
    assert len(aufrufe) == 3
    cf = _zaehler(monkeypatch, curseforge, "search", [])
    asyncio.run(m.search("curseforge", "sodium", ZIEL, "mod", "1.21.1"))
    assert len(cf) == 1


def test_versionen_gemerkt_und_nach_ablauf_neu(monkeypatch):
    roh = [{"id": "v1", "name": "1.0", "game_versions": ["1.21.1"], "loaders": ["fabric"],
            "date_published": "2026-01-01T00:00:00Z", "files": []}]
    aufrufe = _zaehler(monkeypatch, modrinth_api, "fetch_mod_versions", roh)
    uhr = [1000.0]
    monkeypatch.setattr(m.time, "monotonic", lambda: uhr[0])

    erst = asyncio.run(m.list_versions("modrinth", "p1", ZIEL, "1.21.1"))
    # Ein anderer Server (andere Spielversion) nutzt dieselbe Rohliste, bewertet aber selbst
    zweit = asyncio.run(m.list_versions("modrinth", "p1", ZIEL, "1.20.1"))
    assert len(aufrufe) == 1
    assert erst[0]["compatible"] is True and zweit[0]["compatible"] is False

    uhr[0] += m._ANBIETER_TTL + 1
    asyncio.run(m.list_versions("modrinth", "p1", ZIEL, "1.21.1"))
    assert len(aufrufe) == 2


def test_fehler_werden_nicht_gemerkt(monkeypatch):
    aufrufe = _zaehler(monkeypatch, curseforge, "fetch_mod_files", ConflictError("weg"))
    for _ in range(2):
        with pytest.raises(ConflictError):
            asyncio.run(m.list_versions("curseforge", "42", ZIEL))
    assert len(aufrufe) == 2
    assert m._anbieter_cache == {}


def test_cache_ist_begrenzt(monkeypatch):
    _zaehler(monkeypatch, modrinth_api, "fetch_mod_versions", [])
    monkeypatch.setattr(m, "_ANBIETER_MAX", 3)
    for i in range(5):
        asyncio.run(m.list_versions("modrinth", f"p{i}", ZIEL))
    assert len(m._anbieter_cache) == 3
    # Die aeltesten (p0, p1) sind raus, die juengsten bleiben
    assert (modrinth_api.fetch_mod_versions, "p4") in m._anbieter_cache
    assert (modrinth_api.fetch_mod_versions, "p0") not in m._anbieter_cache


def test_anbieter_nutzen_eine_session(monkeypatch):
    class Antwort:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": [], "data": []}

    for modul in (modrinth_api, curseforge):
        aufrufe = []
        monkeypatch.setattr(modul._session, "get", lambda *a, **k: aufrufe.append(a) or Antwort())
        monkeypatch.setattr(modul.requests, "get", lambda *a, **k: pytest.fail("ohne Session"))
        monkeypatch.setattr(curseforge, "CURSEFORGE_API_KEY", "x")
        if modul is modrinth_api:
            modul.search("q", "mod")
            modul.fetch_mod_versions("p")
        else:
            modul.search("q", 6)
            modul.fetch_mod_files(1)
        assert len(aufrufe) == 2
