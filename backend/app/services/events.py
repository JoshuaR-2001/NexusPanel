"""Prozessinterner Pub/Sub-Bus für Live-Ereignisse.

Kennt weder HTTP noch WebSockets noch die Datenbank — nur Topics, Abonnenten
und Queues. Wer publiziert, wartet nie: eine volle Queue verliert ihr ältestes
Ereignis, der betroffene Abonnent wird auf `needs_resync` gesetzt und lädt
seine Ansicht anschließend einmal per REST nach.

**Der Bus lebt im Prozess.** Das Backend läuft als ein Uvicorn ohne
`--workers`; käme ein zweiter Prozess dazu, sähe jeder Client nur die
Ereignisse seines eigenen Prozesses — ohne Fehlermeldung. Der Umstieg wäre
Redis-Pub/Sub hinter genau dieser `publish`-Schnittstelle.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

MAX_QUEUE = 200

_subscriptions: set["Subscription"] = set()


class Subscription:
    """Ein Abonnent — in der Regel eine offene WebSocket-Verbindung."""

    def __init__(self) -> None:
        self.topics: set[str] = set()
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=MAX_QUEUE)
        self.needs_resync: bool = False

    def subscribe(self, topic: str) -> None:
        self.topics.add(topic)

    def unsubscribe(self, topic: str) -> None:
        self.topics.discard(topic)

    def close(self) -> None:
        self.topics.clear()
        _subscriptions.discard(self)

    def deliver(self, event: dict) -> None:
        """Ereignis zustellen. Bei voller Queue das älteste verwerfen."""
        try:
            self.queue.put_nowait(event)
            return
        except asyncio.QueueFull:
            pass

        # Ältestes verwerfen, damit ein langsamer Client den Publisher nicht
        # anhält. Der Client gleicht anschließend per Resync ab.
        try:
            self.queue.get_nowait()
        except asyncio.QueueEmpty:  # pragma: no cover — nur bei Race
            pass
        self.needs_resync = True
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:  # pragma: no cover — nur bei Race
            logger.warning("Ereignis verworfen, Queue blieb voll: %s", event.get("type"))


def subscribe() -> Subscription:
    """Neues Abo anlegen. Der Aufrufer muss `close()` sicherstellen."""
    subscription = Subscription()
    _subscriptions.add(subscription)
    return subscription


def publish(topic: str, event_type: str, data: dict) -> None:
    """Ereignis an alle Abonnenten des Topics zustellen. Blockiert nie."""
    event = {
        "topic": topic,
        "type": event_type,
        "at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    for subscription in list(_subscriptions):
        if topic in subscription.topics:
            subscription.deliver(event)


def subscriber_count(topic: str) -> int:
    """Anzahl Abonnenten eines Topics."""
    return sum(1 for s in _subscriptions if topic in s.topics)


def active_topics() -> set[str]:
    """Alle Topics, für die gerade mindestens ein Abo besteht.

    Der Sampler leitet daraus ab, welche Server er abtasten muss.
    """
    topics: set[str] = set()
    for subscription in _subscriptions:
        topics |= subscription.topics
    return topics
