"""RCON-Client für Minecraft und Factorio Server."""

import asyncio
import struct
from typing import Any


class RconError(Exception):
    pass


async def open_socks5_connection(
    proxy_host: str, proxy_port: int, host: str, port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """TCP-Verbindung über einen SOCKS5-Proxy (ohne Anmeldung, nur CONNECT).

    Für Ziele auf entfernten Nodes: das Backend hat selbst keine Route ins
    WireGuard-Netz, der `wg`-Dienst vermittelt (siehe Multi-Node-Design).
    Nur IPv4-Adressen — genau das, was ein Container im Node-Netz hat.
    """
    import ipaddress

    addr = ipaddress.IPv4Address(host)  # ValueError bei Hostnamen: bewusst
    reader, writer = await asyncio.open_connection(proxy_host, proxy_port)
    try:
        writer.write(b"\x05\x01\x00")  # Version 5, 1 Methode, „keine Anmeldung“
        await writer.drain()
        if await reader.readexactly(2) != b"\x05\x00":
            raise RconError("SOCKS5: Proxy lehnt die Anmeldung ab")
        writer.write(b"\x05\x01\x00\x01" + addr.packed + struct.pack(">H", port))
        await writer.drain()
        reply = await reader.readexactly(4)
        if reply[1] != 0x00:
            raise RconError(f"SOCKS5: Verbindung zum Ziel abgelehnt (Code {reply[1]})")
        # Gebundene Adresse verwerfen (IPv4 = 4 Bytes, IPv6 = 16, Name = 1+n) + Port
        if reply[3] == 0x01:
            await reader.readexactly(4 + 2)
        elif reply[3] == 0x04:
            await reader.readexactly(16 + 2)
        else:
            n = (await reader.readexactly(1))[0]
            await reader.readexactly(n + 2)
    except BaseException:
        writer.close()
        raise
    return reader, writer


class RconClient:
    """Einfacher async RCON-Client (Source RCON Protocol)."""

    def __init__(
        self, host: str, port: int, password: str, proxy: tuple[str, int] | None = None
    ) -> None:
        self.host = host
        self.port = port
        self.password = password
        self.proxy = proxy  # (host, port) eines SOCKS5-Proxys oder None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._request_id = 0

    async def connect(self) -> None:
        """Verbindung herstellen und authentifizieren."""
        try:
            if self.proxy:
                opener = open_socks5_connection(self.proxy[0], self.proxy[1], self.host, self.port)
            else:
                opener = asyncio.open_connection(self.host, self.port)
            self._reader, self._writer = await asyncio.wait_for(opener, timeout=5.0)
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            raise RconError(f"Verbindung fehlgeschlagen: {e}") from e

        # Authentifizierung — Source RCON sendet bei Auth bis zu 2 Pakete:
        # 1. (optional) leeres SERVERDATA_RESPONSE_VALUE (type 0)
        # 2. SERVERDATA_AUTH_RESPONSE (type 2)
        # Minecraft (Paper/Vanilla) sendet meist nur (2) — wir erkennen den
        # Fall am Pakettyp und sparen den 5s-Timeout, der jeden RCON-Call
        # spürbar verzögert hat.
        response = await self._send_packet(3, self.password)  # 3 = SERVERDATA_AUTH
        if response["id"] == -1:
            raise RconError("RCON-Authentifizierung fehlgeschlagen")
        # Nur wenn das erste Paket der Dummy ist (type 0), folgt das echte
        # Auth-Resultat als zweites Paket.
        if response.get("type") == 0:
            try:
                size_data = await asyncio.wait_for(self._reader.readexactly(4), timeout=5.0)
                size = struct.unpack("<i", size_data)[0]
                data = await asyncio.wait_for(self._reader.readexactly(size), timeout=5.0)
                resp_id = struct.unpack("<i", data[0:4])[0]
                if resp_id == -1:
                    raise RconError("RCON-Authentifizierung fehlgeschlagen")
            except asyncio.TimeoutError:
                pass  # Auth war trotzdem OK

    async def command(self, cmd: str) -> str:
        """RCON-Befehl senden und Antwort erhalten."""
        if self._writer is None:
            raise RconError("Nicht verbunden")

        response = await self._send_packet(2, cmd)  # 2 = SERVERDATA_EXECCOMMAND
        return response["body"]

    async def close(self) -> None:
        """Verbindung schließen."""
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass

    async def _send_packet(self, packet_type: int, body: str) -> dict[str, Any]:
        """RCON-Paket senden und Antwort lesen."""
        if self._writer is None or self._reader is None:
            raise RconError("Nicht verbunden")

        self._request_id += 1
        request_id = self._request_id

        # Paket zusammenbauen: Size(4) + ID(4) + Type(4) + Body + \0\0
        body_bytes = body.encode("utf-8")
        payload = struct.pack("<ii", request_id, packet_type) + body_bytes + b"\x00\x00"
        packet = struct.pack("<i", len(payload)) + payload

        # Antwort lesen. OSError gehört dazu: srcds setzt die Verbindung zurück,
        # solange kein rcon_password gesetzt ist — das war sonst ein HTTP 500.
        try:
            self._writer.write(packet)
            await self._writer.drain()
            size_data = await asyncio.wait_for(self._reader.readexactly(4), timeout=10.0)
            size = struct.unpack("<i", size_data)[0]
            data = await asyncio.wait_for(self._reader.readexactly(size), timeout=10.0)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            raise RconError(f"Antwort-Timeout: {e}") from e
        except OSError as e:
            raise RconError(f"Verbindung abgebrochen: {e}") from e

        resp_id = struct.unpack("<i", data[0:4])[0]
        resp_type = struct.unpack("<i", data[4:8])[0]
        resp_body = data[8:-2].decode("utf-8", errors="replace")

        return {"id": resp_id, "type": resp_type, "body": resp_body}


async def execute_rcon_command(
    host: str, port: int, password: str, command: str, proxy: tuple[str, int] | None = None
) -> str:
    """Einzelnen RCON-Befehl ausführen (connect, execute, close)."""
    client = RconClient(host, port, password, proxy=proxy)
    try:
        await client.connect()
        result = await client.command(command)
        return result
    finally:
        await client.close()
