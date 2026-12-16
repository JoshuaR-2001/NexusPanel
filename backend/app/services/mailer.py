"""Schlanker SMTP-Versand für Sicherheitswarnungen.

Bewusst mit der Standardbibliothek (`smtplib`) statt `aiosmtplib`: es geht um
wenige Mails pro Tag an einem Ereignis, das ohnehin selten sein soll. Eine
weitere Laufzeit-Abhängigkeit wäre dafür schlecht investiert. Der blockierende
Aufruf läuft über `asyncio.to_thread`, damit der Event-Loop nicht steht —
dasselbe Muster wie bei den Docker-Aufrufen.

Ohne konfigurierten `smtp_host`/`smtp_from` passiert nichts (Rückgabe `False`).
Das ist der Normalzustand einer frischen Installation und ausdrücklich kein
Fehler: die übrigen Warnkanäle laufen unabhängig weiter.
"""

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)


def _send_sync(to_address: str, subject: str, body: str) -> None:
    """Blockierender Versand — läuft im Thread-Pool."""
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to_address
    msg["Subject"] = subject
    msg["Auto-Submitted"] = "auto-generated"  # keine Abwesenheitsantworten
    msg.set_content(body)

    timeout = settings.smtp_timeout_seconds

    if settings.smtp_port == 465:
        # Implizites TLS
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=timeout, context=context
        ) as server:
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout) as server:
        if settings.smtp_starttls:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


async def send_mail(to_address: str, subject: str, body: str) -> bool:
    """Mail verschicken. Liefert True bei Erfolg.

    Wirft nie — der Aufrufer ist ein Sicherheitspfad, der wegen eines nicht
    erreichbaren Mailservers nicht scheitern darf.
    """
    if not settings.smtp_enabled:
        return False
    if not to_address or "@" not in to_address:
        return False
    # Platzhalter-Adressen aus der Discord-Übernahme (RFC-2606-Domain) können
    # per Definition keine Mail empfangen — der Versuch produziert nur Bounces.
    if to_address.endswith(".invalid"):
        return False

    try:
        await asyncio.to_thread(_send_sync, to_address, subject, body)
        return True
    except Exception as exc:  # noqa: BLE001 — jeder SMTP-Fehler ist hier nicht-fatal
        # Die Empfängeradresse steht bewusst nicht im Log: sie ist ein
        # personenbezogenes Datum und der Kontext ergibt sich aus dem Aufrufer.
        logger.warning("Mailversand fehlgeschlagen (%s): %s", type(exc).__name__, exc)
        return False
