"""Spielserver vor dem Docker-Stopp über seinen Befehlskanal herunterfahren.

Bei manchen Images ist auf SIGTERM kein Verlass (Startskript als PID 1 ohne
Signalweitergabe): Der Docker-Stopp endet dann nach 30 s im SIGKILL, der Stand
seit dem letzten Autosave ist weg. Nennt das Template unter
``rcon.stop_command`` einen Befehl (z. B. ``quit``), schickt das Panel ihn
unmittelbar vor dem Docker-Stopp: Der Server speichert und beendet sich, der
Docker-Stopp kehrt dann nach Sekunden zurück statt nach dem Timeout.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.server import Server
from app.services import expected_stops
from app.services.rcon_adapters import execute as execute_command
from app.services.rcon_config import resolve_rcon
from app.services.templates import get_effective_template

logger = logging.getLogger(__name__)

_pending: set[asyncio.Task] = set()  # hält laufende Sende-Aufgaben am Leben

async def send_stop_command(db: AsyncSession, server: Server) -> bool:
    """Stopp-Befehl des Templates senden. True, wenn einer gesendet wurde."""
    try:
        if not server.container_id or server.status != "running":
            return False
        template = await get_effective_template(db, server.template_name, server.org_id)
        command = ((template or {}).get("rcon") or {}).get("stop_command")
        if not command:
            return False
        rcon = resolve_rcon(template, server)
        if not rcon.available:
            return False
        # Vormerken, sonst meldet der Absturzmelder das gewollte Ende.
        expected_stops.mark_expected(server.container_id)
        target = await asyncio.to_thread(rcon.target_for, server)

        async def _send() -> None:
            try:
                await asyncio.wait_for(execute_command(target, str(command)), timeout=10)
            except Exception as exc:
                # Viele Server schließen beim Beenden die Verbindung, bevor sie antworten.
                logger.debug("Stopp-Befehl für Server %s: %s", server.id, exc)

        # Im Hintergrund senden und nur kurz warten, bis der Befehl sicher draußen ist.
        _pending.add(task := asyncio.create_task(_send()))
        task.add_done_callback(_pending.discard)
        await asyncio.wait({task}, timeout=1.0)
    except Exception:
        # Der Stopp-Befehl ist Kür — er darf den Docker-Stopp nie verhindern
        # (z. B. Container eines entfernten Nodes gerade ohne Adresse).
        logger.exception("Stopp-Befehl für Server %s nicht gesendet", server.id)
        return False
    # Nicht auf das Ende warten: Beendet sich der Container von selbst, startet ihn
    # die Restart-Policy sofort wieder. Der Docker-Stopp des Aufrufers folgt direkt
    # und kehrt zurück, sobald der Server gespeichert und sich beendet hat.
    return True
