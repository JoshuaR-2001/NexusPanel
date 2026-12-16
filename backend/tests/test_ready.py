"""Punkt 11: /ready prüft die Datenbank wirklich und pingt Docker im Thread.

Vorher wurde die Session-Factory nicht aufgerufen — die DB-Prüfung scheiterte
immer und /ready meldete dauerhaft „degraded“.
"""

import asyncio

import app.main as main_modul


def _im_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


class _Client:
    def __init__(self, aufrufe: list[bool], fehler: bool = False):
        self.aufrufe = aufrufe
        self.fehler = fehler

    def ping(self):
        self.aufrufe.append(_im_loop())
        if self.fehler:
            raise ConnectionError("Socket weg")
        return True

    def close(self):
        pass


async def test_ready_ok_und_ping_im_thread(client, monkeypatch):
    aufrufe: list[bool] = []
    monkeypatch.setattr(main_modul, "get_docker_client", lambda: _Client(aufrufe))
    r = await client.get("/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok", "docker": "ok"}
    assert aufrufe == [False]  # genau ein Ping, nicht im Event-Loop


async def test_ready_degraded_wenn_docker_fehlt(client, monkeypatch):
    aufrufe: list[bool] = []
    monkeypatch.setattr(main_modul, "get_docker_client", lambda: _Client(aufrufe, fehler=True))
    r = await client.get("/ready")
    assert r.json() == {"status": "degraded", "db": "ok", "docker": "error"}
