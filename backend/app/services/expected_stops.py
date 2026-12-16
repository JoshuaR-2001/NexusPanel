"""Absicht von Absturz unterscheiden — Zustand rund um Container-Stopps.

Der Docker-Event-Stream meldet nur, *dass* ein Container geendet hat, nie
*warum*. Ein `stop` über das Panel und ein OOM-Kill sehen dort gleich aus, und
auch der Exit-Code hilft nicht: ein sauber gestoppter Container endet mit 143
(SIGTERM), ein abgewürgter oft ebenso.

Deshalb meldet das Panel seine eigenen Eingriffe an: `services/docker.py` legt
vor jedem Stopp eine Markierung ab, `services/docker_events.py` fragt sie ab.
Was ohne Markierung endet, gilt als Absturz.

**Kein Lock.** Alles läuft im selben Event-Loop-Thread, und die verwendeten
dict-Operationen sind in CPython atomar. Käme der Docker-Event-Listener je in
einen eigenen Thread, gehörte hier ein `threading.Lock` hinein.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

# Wie lange eine Panel-Aktion als Erklärung für ein Stopp-Ereignis gilt.
# Großzügig bemessen: `stop` wartet allein schon 30 s auf den Container, ein
# Recreate zieht sich länger. Zu kurz wäre der teurere Fehler — dann meldet das
# Panel den eigenen Neustart als Absturz.
_EXPECTED_TTL = 180.0

# Ruhezeit je Server zwischen zwei Absturzmeldungen. Ein Container mit
# `restart: unless-stopped` in einer Absturzschleife erzeugt sonst im Minutentakt
# Meldungen — Space Engineers beendet sich bei langsamer Simulation selbst und
# wird automatisch neu gestartet, das ist der Regelfall und nicht die Ausnahme.
_CRASH_COOLDOWN = 1800.0

# container_id → Zeitpunkt der Markierung
_expected: dict[str, float] = {}

# server_id → Zeitpunkt der letzten Absturzmeldung
_last_warned: dict[int, float] = {}


def _purge(store: dict, ttl: float, now: float) -> None:
    """Abgelaufene Einträge entfernen, damit die Dicts nicht wachsen."""
    for key in [k for k, stamp in store.items() if now - stamp > ttl]:
        store.pop(key, None)


def mark_expected(container_id: str) -> None:
    """Vormerken, dass das Panel diesen Container gleich stoppt."""
    if not container_id:
        return
    now = time.monotonic()
    _purge(_expected, _EXPECTED_TTL, now)
    _expected[container_id] = now


def was_expected(container_id: str) -> bool:
    """Ob für diesen Container gerade eine Panel-Aktion vorgemerkt ist.

    Die Markierung wird **nicht** verbraucht: ein Neustart erzeugt `die` und
    `start` als zwei Ereignisse, und ein Recreate zusätzlich `destroy`. Sie
    läuft stattdessen nach `_EXPECTED_TTL` von selbst ab.
    """
    if not container_id:
        return False
    now = time.monotonic()
    _purge(_expected, _EXPECTED_TTL, now)
    return container_id in _expected


def should_warn_crash(server_id: int) -> bool:
    """Ob für diesen Server jetzt eine Absturzmeldung rausgehen darf.

    Gibt `True` höchstens einmal je Ruhezeit zurück und merkt sich den
    Zeitpunkt gleich mit — der Aufrufer braucht keinen zweiten Schritt.
    """
    now = time.monotonic()
    _purge(_last_warned, _CRASH_COOLDOWN, now)
    if server_id in _last_warned:
        return False
    _last_warned[server_id] = now
    return True


def reset() -> None:
    """Allen Zustand verwerfen — nur für Tests."""
    _expected.clear()
    _last_warned.clear()
