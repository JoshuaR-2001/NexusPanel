"""WebSocket-Hijacking über Server-Subdomains.

Server-Seiten liegen unter *.BASE_DOMAIN und sind damit same-site zum Panel —
der Browser schickt das SameSite=Strict-Cookie `nx_access` auch an eine
Angreifer-Seite, die `/ws/events` öffnet. Die Cookie-Anmeldung gilt deshalb nur
noch, wenn der Origin die Panel-Domain ist.
"""

import asyncio

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.auth import create_access_token
from app.core.config import settings
from app.main import app as fastapi_app

from tests.conftest import make_user

PANEL = f"https://{settings.nexus_domain}"
ANGREIFER = f"https://sv-boese.{settings.base_domain}"


def _verbinden(**kw) -> int | None:
    """Öffnet /ws/events; liefert den Close-Code oder None, wenn die Verbindung steht."""
    try:
        with TestClient(fastapi_app).websocket_connect("/ws/events", **kw) as ws:
            ws.send_json({"action": "subscribe", "topics": []})
            assert ws.receive_json()["type"] == "subscribed"
            return None
    except WebSocketDisconnect as exc:
        return exc.code


async def test_cookie_von_fremder_subdomain_wird_abgewiesen(db):
    user = await make_user(db, "opfer")
    cookie = {"nx_access": create_access_token(user.id)}
    assert await asyncio.to_thread(_verbinden, cookies=cookie, headers={"Origin": ANGREIFER}) == 4003
    assert await asyncio.to_thread(_verbinden, cookies=cookie, headers={"Origin": "https://evil.example"}) == 4003


async def test_cookie_ohne_origin_wird_abgewiesen(db):
    user = await make_user(db, "opfer")
    cookie = {"nx_access": create_access_token(user.id)}
    assert await asyncio.to_thread(_verbinden, cookies=cookie) == 4001  # Cookie zählt dann nicht als Token


async def test_cookie_von_panel_domain_funktioniert(db):
    user = await make_user(db, "nutzer")
    cookie = {"nx_access": create_access_token(user.id)}
    assert await asyncio.to_thread(_verbinden, cookies=cookie, headers={"Origin": PANEL}) is None


async def test_subprotokoll_token_von_fremdem_origin_wird_abgewiesen(db):
    user = await make_user(db, "nutzer")
    protos = [f"nexus.token.{create_access_token(user.id)}", "nexus"]
    assert await asyncio.to_thread(_verbinden, subprotocols=protos, headers={"Origin": ANGREIFER}) == 4003
    assert await asyncio.to_thread(_verbinden, subprotocols=protos, headers={"Origin": PANEL}) is None
    # Skripte ohne Browser (kein Origin) dürfen weiter per Token kommen.
    assert await asyncio.to_thread(_verbinden, subprotocols=protos) is None


async def test_abgelehnter_websocket_ohne_folgefehler():
    """Ohne Token: genau ein close vor accept (der Server macht daraus 403).

    Starlette reicht die Ausnahme danach an die Fehler-Handler weiter — mit der
    WebSocket-Verbindung statt einer Anfrage. Die griffen auf `request.method` zu
    (Traceback im Log) und dürfen auch keine zweite, JSON-Antwort schicken.
    """
    gesendet = []
    scope = {
        "type": "websocket", "path": "/ws/events", "raw_path": b"/ws/events", "root_path": "",
        "query_string": b"", "headers": [], "subprotocols": [], "scheme": "ws",
        "server": ("test", 80), "client": ("203.0.113.9", 1234),
    }

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        gesendet.append(message)

    await fastapi_app(scope, receive, send)
    assert gesendet == [{"type": "websocket.close", "code": 4001, "reason": "Token fehlt"}]
