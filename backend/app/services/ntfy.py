"""Push-Benachrichtigungen über einen selbst gehosteten ntfy-Server.

Der Kanal hängt an genau einer Stelle: `services/notifications.create_notification`
ruft `push_for_user()` auf, nachdem die Zeile geschrieben und das Live-Ereignis
publiziert wurde. Wer eine neue Benachrichtigungsart einführt, bekommt Push
damit automatisch — es gibt keine zweite Liste zu pflegen.

**Das Topic ist zugleich Adresse und Geheimnis.** Der ntfy-Server läuft mit
`auth-default-access: read-only`: anonym lesen darf jeder, der den Topic-Namen
kennt, schreiben nur das Panel mit seinem Token. Der Name ist deshalb ein
128-Bit-Zufallswert und darf nirgends auftauchen, wo er nicht hingehört —
weder im Log noch in einer Fehlermeldung.

**Veröffentlicht wird als JSON, nicht über die `Title:`-Header.** HTTP-Header
sind auf Latin-1 beschränkt; „Neue Antwort auf dein Ticket — Wüstenserver"
oder ein Emoji im Servernamen zerlegt httpx dort mit einem UnicodeEncodeError.
Der JSON-Body ist UTF-8 und hat das Problem nicht.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User

logger = logging.getLogger(__name__)

# Präfix, damit ein Topic auf dem Server als Panel-Topic erkennbar bleibt.
_TOPIC_PREFIX = "nx-"

# 16 Byte = 32 Hex-Zeichen = 128 Bit. Erraten ist damit aussichtslos, und der
# Name bleibt kurz genug, um im Zweifel abgetippt zu werden.
_TOPIC_BYTES = 16

# Anzeigename, den die ntfy-App nach dem Scannen für das Abo verwendet.
_DISPLAY_NAME = "NexusPanel"

# Ereignisart → (Kategorie, ntfy-Priorität 1–5, Tags).
# Die Kategorie ist das, was der Nutzer im Profil schaltet: vier verständliche
# Schalter statt elf Typnamen. Ein neuer Typ, der hier fehlt, landet über
# `_category_for` in "other" und wird standardmäßig zugestellt — lieber eine
# Meldung zu viel als eine verpasste.
_TYPE_RULES: dict[str, tuple[str, int, list[str]]] = {
    "ticket_reply": ("tickets", 3, ["speech_balloon"]),
    "ticket_comment": ("tickets", 3, ["speech_balloon"]),
    "ticket": ("tickets", 3, ["ticket"]),
    "server_transfer": ("server", 3, ["package"]),
    "server_crash": ("server", 4, ["rotating_light"]),
    # Gewollte Zustandswechsel — normale Priorität, sie sind keine Störung.
    "server_action": ("server", 3, ["arrows_counterclockwise"]),
    "server_schedule": ("server", 3, ["alarm_clock"]),
    "invoice": ("billing", 3, ["receipt"]),
}

# Alles, was mit diesen Präfixen beginnt, gilt als Sicherheitsmeldung.
# security_alerts.py vergibt den Typ dynamisch (login_locked, …), eine feste
# Liste würde dort still veralten.
_SECURITY_PREFIXES = ("login_", "security")

# Priorität 5 („max") klingelt auch im Fokusmodus. Das ist bei einer
# Kontosperre gewollt und bei einer Rechnung nicht.
_SECURITY_RULE = ("security", 5, ["warning"])

_DEFAULT_RULE = ("other", 3, ["bell"])

# Alle Kategorien, die im Profil geschaltet werden können.
CATEGORIES = ("tickets", "server", "billing", "security", "other")

# Laufende Push-Tasks. Ohne diese Referenz sammelt der Garbage Collector einen
# Task ein, auf den niemand wartet — die Nachricht verschwindet dann sporadisch
# und nicht reproduzierbar (CPython hält nur schwache Referenzen auf Tasks).
_pending: set[asyncio.Task] = set()


def is_enabled() -> bool:
    """Ob der Push-Kanal überhaupt konfiguriert ist."""
    return settings.ntfy_enabled


def generate_topic() -> str:
    """Neuen, nicht erratbaren Topic-Namen erzeugen."""
    return f"{_TOPIC_PREFIX}{secrets.token_hex(_TOPIC_BYTES)}"


def subscribe_url(topic: str) -> str:
    """Öffentliche Adresse des Topics — für Browser und zum Abtippen."""
    return f"https://{settings.ntfy_public_domain}/{topic}"


def deep_link(topic: str) -> str:
    """`ntfy://`-Link, den die Handy-App direkt als Abo übernimmt.

    Ein `https://`-Link taugt dafür nicht: Android öffnet ihn im Browser statt
    in der App. Das Token steckt bewusst nicht darin — der Server erlaubt
    anonymes Lesen, und die App kann im Deep-Link ohnehin keines übernehmen.
    """
    return f"ntfy://{settings.ntfy_public_domain}/{topic}?display={_DISPLAY_NAME}"


def _category_for(notification_type: str) -> tuple[str, int, list[str]]:
    """Regel für eine Ereignisart ermitteln."""
    if notification_type in _TYPE_RULES:
        return _TYPE_RULES[notification_type]
    if notification_type.startswith(_SECURITY_PREFIXES):
        return _SECURITY_RULE
    return _DEFAULT_RULE


def wants_category(ntfy_events: str | None, category: str) -> bool:
    """Ob der Nutzer diese Kategorie erhalten will.

    `NULL` heißt „alles" — so bekommt ein frisch gekoppeltes Gerät sofort
    etwas zu sehen, ohne dass jemand erst Schalter umlegen muss. Kaputtes JSON
    wird wie `NULL` behandelt: ein Datenfehler darf keine Sicherheitswarnung
    verschlucken.
    """
    if not ntfy_events:
        return True
    try:
        allowed = json.loads(ntfy_events)
    except (ValueError, TypeError):
        logger.warning("ntfy_events ist kein gültiges JSON — sende alles")
        return True
    if not isinstance(allowed, list):
        return True
    return category in allowed


def _click_url(data: dict | None) -> str:
    """Ziel des Antippens — möglichst die betroffene Seite, sonst das Panel."""
    base = f"https://{settings.nexus_domain}"
    if not data:
        return base
    if ticket_id := data.get("ticket_id"):
        return f"{base}/tickets/{ticket_id}"
    if server_id := data.get("server_id"):
        return f"{base}/servers/{server_id}"
    if data.get("invoice_id"):
        return f"{base}/billing"
    return base


async def send(
    topic: str,
    title: str,
    message: str,
    *,
    priority: int = 3,
    tags: list[str] | None = None,
    click: str | None = None,
) -> bool:
    """Eine Nachricht veröffentlichen. Gibt zurück, ob sie angenommen wurde.

    Wirft nicht: der Aufrufer ist in der Regel ein Hintergrund-Task, und ein
    nicht erreichbarer ntfy-Server darf keine Panel-Aktion scheitern lassen.
    """
    if not is_enabled():
        return False

    payload: dict = {
        "topic": topic,
        "title": title,
        "message": message,
        "priority": priority,
    }
    if tags:
        payload["tags"] = tags
    if click:
        payload["click"] = click

    headers = {}
    if settings.ntfy_token:
        headers["Authorization"] = f"Bearer {settings.ntfy_token}"

    try:
        async with httpx.AsyncClient(timeout=settings.ntfy_timeout_seconds) as client:
            response = await client.post(
                settings.ntfy_url.rstrip("/") + "/",
                json=payload,
                headers=headers,
            )
        if response.status_code >= 400:
            # Ohne Topic-Namen: der steht sonst im Logfile und ist das Geheimnis.
            logger.warning(
                "ntfy hat die Nachricht abgelehnt (HTTP %s): %s",
                response.status_code,
                response.text[:200],
            )
            return False
        return True
    except httpx.HTTPError as exc:
        logger.warning("ntfy nicht erreichbar: %s", exc)
        return False


def _spawn(coro) -> None:
    """Coroutine als Hintergrund-Task starten und die Referenz halten."""
    task = asyncio.create_task(coro)
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def push_for_user(
    db: AsyncSession,
    user_id: int,
    notification_type: str,
    title: str,
    message: str,
    data: dict | None = None,
) -> None:
    """Push für eine Panel-Benachrichtigung anstoßen — ohne zu blockieren.

    Die Einstellungen des Nutzers werden **hier** gelesen, in der Session des
    Aufrufers. Der eigentliche Versand läuft danach als loser Task: dessen
    Lebensdauer überschreitet die der Request-Session, er dürfte sie also nicht
    mehr anfassen.

    Wie beim Live-Ereignis geht der Push raus, bevor der Aufrufer committet —
    ein anschließendes Rollback erzeugt damit eine Push-Nachricht ohne
    zugehörige Zeile in der Datenbank. Bewusst hingenommen, weil die Alternative
    ein Commit-Hook je Aufrufer wäre und ein Rollback an diesen Stellen den
    Vorgang ohnehin abbricht.
    """
    if not is_enabled():
        return

    result = await db.execute(
        select(User.ntfy_topic, User.ntfy_enabled, User.ntfy_events).where(
            User.id == user_id
        )
    )
    row = result.first()
    if row is None:
        return

    topic, enabled, events = row
    if not enabled or not topic:
        return

    category, priority, tags = _category_for(notification_type)
    if not wants_category(events, category):
        return

    _spawn(
        send(
            topic,
            title,
            message,
            priority=priority,
            tags=tags,
            click=_click_url(data),
        )
    )
