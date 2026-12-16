"""Warnungen an Nutzer bei verdächtigen Anmeldeversuchen.

Vier Kanäle, alle unabhängig voneinander:

1. **Panel-Benachrichtigung** (Glocke) — immer, braucht keine Konfiguration.
2. **Login-Seite** — kein Kanal in diesem Modul: der Hinweis entsteht direkt aus
   der Fehlermeldung von `api/auth.login`.
3. **Discord-DM** — nur bei verknüpftem Discord-Konto und konfiguriertem Bot.
4. **E-Mail** — nur bei konfiguriertem SMTP.

Kein Kanal darf einen anderen mitreißen und keiner darf den Login-Pfad
aufhalten: der Versand läuft als Hintergrund-Task, jeder Kanal in seinem eigenen
`try`.

Ausgelöst wird **nur beim Übergang** in die Sperre, nicht bei jedem Fehlversuch —
und höchstens **einmal je Konto und Zeitfenster** (`login_failure_window_minutes`).
Gesperrt wird je Konto und IP: ein Angriff von K Adressen setzt K Sperren, und
ohne diese Drosselung bekäme der Betroffene K Warnungen. Die Warnung würde
selbst zur Belästigung.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import settings
from app.models.base import get_async_session_factory
from app.models.notification import Notification
from app.models.user import User
from app.services import discord_api
from app.services.notifications import create_notification
from app.services.mailer import send_mail

logger = logging.getLogger(__name__)

# Referenzen auf laufende Hintergrund-Tasks. Ohne das kann der Garbage
# Collector einen Task einsammeln, bevor er fertig ist — `asyncio.create_task`
# hält selbst keine starke Referenz.
_background_tasks: set[asyncio.Task] = set()

NOTIFICATION_TYPE_LOCKED = "security.login_locked"
NOTIFICATION_TYPE_FAILED = "security.failed_logins"


def _spawn(coro) -> None:
    """Hintergrund-Task starten und bis zum Ende referenziert halten."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _format_time(value: datetime) -> str:
    return value.strftime("%d.%m.%Y %H:%M UTC")


# „Schon gewarnt?“ prüfen und die Panel-Meldung schreiben geschieht unter einem
# Lock — sonst sähen sich zwei fast gleichzeitige Sperren beide als die erste.
# Ein Lock je Event-Loop: ein asyncio.Lock gehört zu der Loop, in der er warten
# musste, und die Tests starten mehrere Loops.
_lock_alert_guard: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def _lock_alert_lock() -> asyncio.Lock:
    global _lock_alert_guard
    loop = asyncio.get_running_loop()
    if _lock_alert_guard is None or _lock_alert_guard[0] is not loop:
        _lock_alert_guard = (loop, asyncio.Lock())
    return _lock_alert_guard[1]


async def _lock_alert_sent_recently(user_id: int) -> bool:
    """Ging im Zeitfenster schon eine Sperr-Warnung an dieses Konto?

    Merkmal ist die Panel-Benachrichtigung: sie entsteht als erster Kanal jeder
    Warnung und überlebt einen Neustart des Backends.
    """
    since = datetime.now(timezone.utc) - timedelta(
        minutes=settings.login_failure_window_minutes
    )
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(Notification.id)
            .where(
                Notification.user_id == user_id,
                Notification.type == NOTIFICATION_TYPE_LOCKED,
                Notification.created_at >= since,
            )
            .limit(1)
        )
        return result.first() is not None


async def _add_notification(
    user_id: int, notif_type: str, title: str, message: str, data: dict
) -> None:
    """Panel-Benachrichtigung schreiben (eigene Session, sofort committet).

    Läuft über `create_notification`, damit die Meldung auch live an der Glocke
    ankommt statt erst nach einem Neuladen.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        await create_notification(
            db,
            user_id=user_id,
            type=notif_type,
            title=title,
            message=message,
            data=data,
        )
        await db.commit()


async def _deliver_lock_alert(
    user_id: int,
    username: str,
    email: str | None,
    discord_id: str | None,
    ip_address: str,
    locked_until: datetime,
    minutes: int,
    failure_count: int,
) -> None:
    """Alle Kanäle bedienen — höchstens einmal je Konto und Zeitfenster.

    Jeder Fehler bleibt lokal. `failure_count` sind die Fehlversuche von dieser
    einen IP, die die Sperre ausgelöst haben.
    """
    until_text = _format_time(locked_until)
    window = settings.login_failure_window_minutes
    title = "Anmeldungen von einer IP-Adresse gesperrt"
    message = (
        f"Nach {failure_count} fehlgeschlagenen Anmeldeversuchen von der IP-Adresse "
        f"{ip_address} sind Anmeldungen für dein Konto von dieser Adresse für "
        f"{minutes} Minuten gesperrt (bis {until_text}). Von anderen Adressen aus "
        "kannst du dich weiter anmelden. Warst du das nicht, ändere bitte dein "
        f"Passwort. Weitere Sperren für dein Konto werden in den nächsten {window} "
        "Minuten nicht einzeln gemeldet."
    )

    async with _lock_alert_lock():
        try:
            if await _lock_alert_sent_recently(user_id):
                logger.info(
                    "Sperr-Warnung an Konto %s entfällt: im Zeitfenster schon gewarnt",
                    user_id,
                )
                return
        except Exception as exc:  # noqa: BLE001
            # Lieber eine Warnung zu viel als eine verschluckte.
            logger.warning("Prüfung auf frühere Sperr-Warnung fehlgeschlagen: %s", exc)

        # 1. Panel-Benachrichtigung — zugleich das Merkmal „gewarnt“
        try:
            await _add_notification(
                user_id,
                NOTIFICATION_TYPE_LOCKED,
                title,
                message,
                {
                    "ip_address": ip_address,
                    "locked_until": locked_until.isoformat(),
                    "failure_count": failure_count,
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Sicherheitswarnung (Panel) fehlgeschlagen: %s", exc)

    # 3. Discord-DM
    if discord_id:
        try:
            await discord_api.send_direct_message(
                discord_id,
                f"**NexusPanel — {title}**\n{message}\n\n"
                f"Panel: https://{settings.nexus_domain}",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Sicherheitswarnung (Discord) fehlgeschlagen: %s", exc)

    # 4. E-Mail
    if email:
        try:
            await send_mail(
                email,
                f"[NexusPanel] {title}",
                f"Hallo {username},\n\n"
                f"{message}\n\n"
                f"Panel: https://{settings.nexus_domain}\n\n"
                "Diese Nachricht wurde automatisch erzeugt.\n",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Sicherheitswarnung (Mail) fehlgeschlagen: %s", exc)


def alert_account_locked(
    user: User,
    ip_address: str,
    locked_until: datetime,
    minutes: int,
    failure_count: int,
) -> None:
    """Warnung auslösen, dass Anmeldungen für ein Konto von einer IP gesperrt sind
    (nicht blockierend; höchstens eine Warnung je Konto und Zeitfenster).

    Die Felder werden hier ausgelesen und als einfache Werte übergeben: das
    `User`-Objekt gehört zu einer Session, die längst geschlossen ist, wenn der
    Hintergrund-Task läuft.
    """
    _spawn(
        _deliver_lock_alert(
            user_id=user.id,
            username=user.username,
            email=user.email,
            discord_id=getattr(user, "discord_id", None),
            ip_address=ip_address,
            locked_until=locked_until,
            minutes=minutes,
            failure_count=failure_count,
        )
    )


async def _deliver_failed_since_login(user_id: int, count: int) -> None:
    try:
        await _add_notification(
            user_id,
            NOTIFICATION_TYPE_FAILED,
            "Fehlgeschlagene Anmeldeversuche",
            (
                f"Seit deiner letzten erfolgreichen Anmeldung gab es {count} "
                "fehlgeschlagene Anmeldeversuche mit deinem Benutzernamen. "
                "Warst du das nicht, prüfe bitte dein Passwort."
            ),
            {"failure_count": count},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Hinweis auf Fehlversuche fehlgeschlagen: %s", exc)


# Ab wie vielen Fehlversuchen seit der letzten erfolgreichen Anmeldung nach dem
# Login ein Hinweis erscheint. Ein oder zwei Vertipper sind Alltag und keine
# Meldung wert.
FAILED_SINCE_LOGIN_THRESHOLD = 3


def notify_failed_attempts_since_login(user: User, count: int) -> None:
    """Nach erfolgreichem Login auf Fehlversuche hinweisen (nur Panel-Kanal).

    Bewusst ohne Mail und Discord: das hier ist eine Information, kein Alarm —
    die Person ist ja gerade erfolgreich angemeldet.
    """
    if count < FAILED_SINCE_LOGIN_THRESHOLD:
        return
    _spawn(_deliver_failed_since_login(user.id, count))
