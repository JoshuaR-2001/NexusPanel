"""Brute-Force-Schutz für den Login: Zählung, progressive Sperre, Protokoll.

Zwei Sperren laufen parallel, weil sie zwei verschiedene Angriffe abdecken:

* **Konto + IP** (Schlüssel = `benutzername|ip`): jemand probiert von einer
  Adresse aus Passwörter gegen ein bestimmtes Konto. Schwelle bewusst niedrig.
* **IP**: jemand probiert *ein* Passwort gegen *viele* Konten (Passwort-Spraying).
  Der Konto-Zähler sieht davon nichts — jedes Konto hat ja nur einen Versuch.
  Die IP-Schwelle liegt höher, weil hinter einer IP ein ganzes Büro oder ein
  Mobilfunk-NAT sitzen kann.

Bis S11 (2026-11-13) galt die erste Sperre dem Benutzernamen allein. Damit
konnte jeder ohne Zugangsdaten jedes Konto aussperren — auch den Super-Admin —
mit fünf falschen Passwörtern, eskalierend bis 24 Stunden und beliebig
wiederholbar. Jetzt sperrt ein Angreifer nur noch seine eigene Adresse aus.
Gegen verteiltes Durchprobieren von vielen Adressen aus bremst stattdessen eine
**kontoweite Verzögerung** (`account_delay_seconds`): ab `login_max_failures`
Fehlversuchen im Zeitfenster wartet jeder weitere Versuch vor der
Passwortprüfung eine Sekunde länger, höchstens zehn — auch ein erfolgreicher
(I6, siehe `api/auth._wait_account_delay`). Der Zähler ist ein reines
Zeitfenster; Versuche gegen eine aktive Sperre zählen dort nicht mit.
Alte Sperr-Zeilen je Benutzername (`SCOPE_ACCOUNT`) bleiben lesbar und
entsperrbar, werden aber nicht mehr durchgesetzt.

Als IP zählt bei IPv6 das /64-Netz (`core.ip_key`, I7) — in den Sperrschlüsseln
und in der gezählten Spalte `login_attempts.ip_address`. Sonst bekäme ein
Angreifer mit einem /64 für jede seiner 2^64 Adressen frische Versuche.

Gesperrt wird pro **Zeichenkette**, nicht pro User-ID. Ein Benutzername, den es
gar nicht gibt, läuft damit in dieselbe Sperre wie ein echter — die Antwort ist
in beiden Fällen identisch und verrät nicht, ob das Konto existiert. Das war die
Bedingung dafür, die Sperrmeldung überhaupt auf der Login-Seite anzeigen zu
können, ohne die Enumeration-Härtung (A2, 2026-07-16) aufzugeben.

**Eigene DB-Session, bewusst.** `models.base.get_db` rollt die Request-Session
bei jeder Exception zurück — ein fehlgeschlagener Login endet immer mit
`UnauthorizedError`. Würde der Guard die Request-Session mitbenutzen, wäre
ausgerechnet das Protokoll der Fehlversuche nach dem Rollback wieder weg. Jeder
Schreibvorgang hier committet deshalb sofort und für sich.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.ip_key import ip_key
from app.models.base import get_async_session_factory
from app.models.login_security import LoginAttempt, LoginLockout
from app.models.user import User

logger = logging.getLogger(__name__)


# --- Gründe für einen protokollierten Versuch -----------------------------
# Bewusst grobkörnig: der Grund landet im Admin-Panel, nicht in der Antwort an
# den Client. Nach außen sind alle Fehlschläge ununterscheidbar.
REASON_BAD_PASSWORD = "bad_password"
REASON_UNKNOWN_USER = "unknown_user"
REASON_INACTIVE = "inactive"
REASON_LOCKED = "locked"          # Versuch, während eine Sperre aktiv war
REASON_SUCCESS = "success"
# Passwort stimmte, der 2FA-Code nicht. Zählt bewusst als vollwertiger
# Fehlversuch: ein sechsstelliger Code hat nur eine Million Möglichkeiten und
# wäre ohne Sperre in überschaubarer Zeit durchprobierbar.
REASON_BAD_TOTP = "bad_totp"

# Sperre allein auf den Benutzernamen — nur noch Alt-Zeilen aus der Zeit vor
# S11. Sie bleiben im Admin-Panel lesbar und entsperrbar, gelten aber nicht mehr.
SCOPE_ACCOUNT = "account"
SCOPE_ACCOUNT_IP = "account_ip"
SCOPE_IP = "ip"

# Ein leerer Benutzername (oder nur Leerzeichen) bekommt einen festen Platzhalter,
# damit der Sperrschlüssel nie leer ist.
_EMPTY_USERNAME_KEY = "(leer)"

# Obergrenze der kontoweiten Verzögerung: der echte Nutzer soll nach einem
# Vertipper nicht minutenlang warten, nur weil gerade jemand anderes sein Konto
# durchprobiert.
_MAX_ACCOUNT_DELAY_SECONDS = 10.0


def normalize_username(raw: str | None) -> str:
    """Zähl- und Sperrschlüssel aus der Benutzereingabe.

    Kleinschreibung und getrimmt, damit `Admin `, `admin` und `ADMIN` denselben
    Zähler treffen — sonst wären fünf Schreibweisen fünf freie Kontingente.
    """
    key = (raw or "").strip().lower()
    if not key:
        return _EMPTY_USERNAME_KEY
    return key[:150]


def _account_ip_key(username_key: str, ip_address: str) -> str:
    """Sperrschlüssel für Konto + IP, gekürzt auf die Breite von `lock_key`."""
    return f"{username_key}|{ip_address[:45]}"[:150]


def _lock_durations() -> list[int]:
    """Eskalationsstufen in Minuten, aus der Konfiguration."""
    parts = []
    for chunk in str(settings.login_lock_durations_minutes).split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            value = int(chunk)
        except ValueError:
            continue
        if value > 0:
            parts.append(value)
    # Fällt die Konfiguration aus, lieber die Vorgabe als gar keine Sperre.
    return parts or [5, 15, 60, 1440]


def _duration_for_level(level: int) -> int:
    """Sperrdauer in Minuten für eine Eskalationsstufe (1-basiert).

    Über die letzte definierte Stufe hinaus bleibt es bei der längsten Dauer —
    die Eskalation läuft nicht ins Unendliche.
    """
    durations = _lock_durations()
    index = min(max(level, 1), len(durations)) - 1
    return durations[index]


def _utcnow() -> datetime:
    """Aktuelle UTC-Zeit, auf ganze Sekunden abgeschnitten.

    Die Mikrosekunden müssen weg: MySQL legt `DATETIME` ohne Bruchteile an und
    **rundet** beim Speichern. Eine um 16:18:39.7 gesetzte Fünf-Minuten-Sperre
    landet dadurch als 16:23:40 in der Tabelle — beim Zurücklesen sind es 300,3
    statt 300 Sekunden, und die aufrundende Minutenangabe macht daraus „noch 6
    Minuten" für eine Sperre, die 5 Minuten dauert.
    """
    return datetime.now(timezone.utc).replace(microsecond=0)


def _as_aware(value: datetime | None) -> datetime | None:
    """MySQL liefert `DATETIME` ohne Zeitzone zurück — hier wieder anheften.

    Geschrieben wird immer UTC (`_utcnow`), gelesen je nach Treiber mal mit,
    mal ohne `tzinfo`. Ohne diese Normalisierung wirft jeder Vergleich einen
    `TypeError` ("can't compare offset-naive and offset-aware datetimes").
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


@dataclass
class LockStatus:
    """Eine aktive Sperre."""

    scope: str
    key: str
    locked_until: datetime
    level: int

    @property
    def retry_after_seconds(self) -> int:
        remaining = (self.locked_until - _utcnow()).total_seconds()
        return max(1, int(remaining + 0.999))

    @property
    def retry_after_minutes(self) -> int:
        return max(1, (self.retry_after_seconds + 59) // 60)


@dataclass
class FailureOutcome:
    """Ergebnis eines protokollierten Fehlversuchs."""

    locked: bool
    lock: LockStatus | None
    account_ip_failures: int
    ip_failures: int
    # True, wenn genau *dieser* Versuch eine Konto+IP-Sperre ausgelöst hat. Nur
    # dann werden die Warnkanäle bedient — sonst bekäme der Nutzer bei jedem
    # weiteren Versuch des Angreifers eine neue Mail.
    newly_locked_account: bool = False


def _key_conditions(username_key: str | None, ip_address: str | None) -> list:
    """WHERE-Bedingungen für einen Zählschlüssel: Konto, IP oder beides."""
    conditions = []
    if username_key is not None:
        conditions.append(LoginAttempt.username_key == username_key)
    if ip_address is not None:
        conditions.append(LoginAttempt.ip_address == ip_address)
    return conditions


async def _last_success_at(
    db: AsyncSession,
    *,
    username_key: str | None = None,
    ip_address: str | None = None,
) -> datetime | None:
    """Zeitpunkt der letzten erfolgreichen Anmeldung für einen Schlüssel."""
    result = await db.execute(
        select(func.max(LoginAttempt.created_at)).where(
            *_key_conditions(username_key, ip_address),
            LoginAttempt.reason == REASON_SUCCESS,
        )
    )
    return _as_aware(result.scalar())


async def _count_recent(
    db: AsyncSession,
    since: datetime,
    *,
    reset_on_success: bool,
    username_key: str | None = None,
    ip_address: str | None = None,
    count_locked: bool = True,
) -> int:
    """Fehlversuche seit `since` für einen Schlüssel zählen.

    Der Schlüssel ist ein Konto, eine IP oder beides zusammen.
    Erfolgreiche Anmeldungen zählen nicht mit — die Zeile hat `reason=success`.
    `count_locked=False` lässt auch Versuche gegen eine aktive Sperre
    (`REASON_LOCKED`) weg.

    `reset_on_success` schneidet die Zählung zusätzlich beim letzten
    erfolgreichen Login *für denselben Schlüssel* ab. Für die Zähler eines
    **Kontos** ist das zwingend: sonst zählen Fehlversuche von *vor* der
    erfolgreichen Anmeldung weiter mit, und wer sich nach drei Vertippern
    korrekt anmeldet, wäre beim nächsten Vertipper sofort gesperrt (bzw.
    verzögert). Das Zurücksetzen der Sperr-Zeile allein genügt nicht — gezählt
    wird hier, nicht dort. Beim Konto+IP-Zähler zählt dabei nur ein Erfolg von
    derselben IP: meldet sich der echte Nutzer zwischendurch von seiner Adresse
    an, bekommt ein Angreifer an einer anderen Adresse dadurch keine frischen
    Versuche.

    Für den **IP**-Zähler bewusst `False`: dass sich von einer IP jemand
    erfolgreich anmeldet, sagt nichts darüber aus, ob von derselben IP nebenbei
    andere Konten durchprobiert werden. Ein Angreifer mit einem eigenen gültigen
    Konto könnte den Spraying-Zähler sonst beliebig oft selbst zurücksetzen.
    """
    conditions = [
        *_key_conditions(username_key, ip_address),
        LoginAttempt.created_at >= since,
        LoginAttempt.reason != REASON_SUCCESS,
    ]
    if not count_locked:
        conditions.append(LoginAttempt.reason != REASON_LOCKED)

    if reset_on_success:
        last_success = await _last_success_at(
            db, username_key=username_key, ip_address=ip_address
        )
        if last_success is not None:
            conditions.append(LoginAttempt.created_at > last_success)
            # Randfall: die Spalte ist sekundengenau (MySQL `DATETIME` ohne
            # Bruchteile). Fehlversuche in **derselben Sekunde** wie der
            # erfolgreiche Login fallen damit aus der Zählung. Bewusst so:
            # `>` hält die Zusage „ein erfolgreicher Login setzt den Zähler
            # zurück" sauber ein, und um die Lücke zu nutzen, müsste jemand
            # bereits einen erfolgreichen Login haben — dann kennt er das
            # Passwort ohnehin. Mit `>=` würden umgekehrt Altlasten aus der
            # Sekunde vor dem Login weiterzählen, was echte Nutzer trifft.

    result = await db.execute(
        select(func.count()).select_from(LoginAttempt).where(*conditions)
    )
    return int(result.scalar() or 0)


async def _get_lockout(db: AsyncSession, scope: str, key: str) -> LoginLockout | None:
    result = await db.execute(
        select(LoginLockout).where(
            LoginLockout.scope == scope, LoginLockout.lock_key == key
        )
    )
    return result.scalar_one_or_none()


async def _get_or_create_lockout(
    db: AsyncSession, scope: str, key: str
) -> LoginLockout:
    """Sperr-Zeile holen oder anlegen.

    Zwei gleichzeitige Fehlversuche können beide feststellen, dass es die Zeile
    noch nicht gibt. Der `UNIQUE`-Constraint fängt das ab; hier wird der Konflikt
    aufgelöst statt den Login mit einem 500er zu beenden.
    """
    existing = await _get_lockout(db, scope, key)
    if existing is not None:
        return existing

    row = LoginLockout(scope=scope, lock_key=key, level=0, failed_count=0)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        existing = await _get_lockout(db, scope, key)
        if existing is None:
            # Sollte nicht vorkommen; dann lieber ohne Sperrzeile weiterlaufen,
            # als den Login-Endpoint mit einem 500er zu beenden.
            raise
        return existing
    return row


def _active_lock(row: LoginLockout | None) -> LockStatus | None:
    """LockStatus, wenn die Sperre gerade greift — sonst None."""
    if row is None:
        return None
    until = _as_aware(row.locked_until)
    if until is None or until <= _utcnow():
        return None
    return LockStatus(scope=row.scope, key=row.lock_key, locked_until=until, level=row.level)


async def check_lockout(username_raw: str | None, ip_address: str) -> LockStatus | None:
    """Prüft vor der Passwortprüfung, ob Konto+IP oder die IP gesperrt sind.

    Die Konto+IP-Sperre wird zuerst geprüft: sie ist für den legitimen Nutzer
    die aussagekräftigere Meldung. Alt-Zeilen je Benutzername allein
    (`SCOPE_ACCOUNT`) werden bewusst nicht mehr abgefragt (S11).
    """
    username_key = normalize_username(username_raw)
    ip_address = ip_key(ip_address)
    factory = get_async_session_factory()
    async with factory() as db:
        account_ip_lock = _active_lock(
            await _get_lockout(
                db, SCOPE_ACCOUNT_IP, _account_ip_key(username_key, ip_address)
            )
        )
        if account_ip_lock is not None:
            return account_ip_lock
        return _active_lock(await _get_lockout(db, SCOPE_IP, ip_address))


async def account_delay_seconds(username_raw: str | None) -> float:
    """Kontoweite Wartezeit vor der Passwortprüfung (S11, I6).

    Zählt die Fehlversuche des Kontos über **alle** IPs im Zeitfenster
    `login_failure_window_minutes`. Unter `login_max_failures` gibt es keine
    Wartezeit, ab dort eine Sekunde je Fehlversuch, höchstens
    `_MAX_ACCOUNT_DELAY_SECONDS`.

    Bremst verteiltes Durchprobieren, ohne das Konto zu sperren. Zwei Regeln:

    * **Reines Zeitfenster** — ein erfolgreicher Login setzt den Zähler nicht
      zurück. Sonst verriete das plötzliche Ende der Verzögerung, dass sich
      gerade jemand erfolgreich angemeldet hat — und damit, dass es das Konto
      gibt.
    * **Versuche gegen eine aktive Sperre zählen nicht** (`REASON_LOCKED`). Die
      Antwort darauf kostet keinen bcrypt-Durchlauf; zählten sie mit, hielte
      eine einzige gesperrte IP, die weiter anklopft, jede Anmeldung des
      Inhabers dauerhaft bei der Obergrenze.
    """
    username_key = normalize_username(username_raw)
    window_start = _utcnow() - timedelta(minutes=settings.login_failure_window_minutes)

    factory = get_async_session_factory()
    async with factory() as db:
        failures = await _count_recent(
            db,
            window_start,
            username_key=username_key,
            reset_on_success=False,
            count_locked=False,
        )

    if failures < settings.login_max_failures:
        return 0.0
    return min(
        float(failures - settings.login_max_failures + 1), _MAX_ACCOUNT_DELAY_SECONDS
    )


async def record_failure(
    username_raw: str | None,
    ip_address: str,
    user_agent: str | None,
    reason: str,
    user_id: int | None = None,
) -> FailureOutcome:
    """Fehlversuch protokollieren und ggf. sperren."""
    username_key = normalize_username(username_raw)
    ip_address = ip_key(ip_address)
    now = _utcnow()
    window_start = now - timedelta(minutes=settings.login_failure_window_minutes)

    factory = get_async_session_factory()
    async with factory() as db:
        db.add(
            LoginAttempt(
                username_key=username_key,
                username_raw=(username_raw or "")[:150],
                user_id=user_id,
                ip_address=ip_address[:45],
                user_agent=(user_agent or None) and user_agent[:300],
                reason=reason,
                created_at=now,
            )
        )
        await db.flush()

        account_ip_failures = await _count_recent(
            db,
            window_start,
            username_key=username_key,
            ip_address=ip_address[:45],
            reset_on_success=True,
        )
        ip_failures = await _count_recent(
            db,
            window_start,
            ip_address=ip_address[:45],
            reset_on_success=False,
        )

        newly_locked_account = False
        active: LockStatus | None = None

        # --- Konto + IP ---
        if account_ip_failures >= settings.login_max_failures:
            row = await _get_or_create_lockout(
                db, SCOPE_ACCOUNT_IP, _account_ip_key(username_key, ip_address)
            )
            row.failed_count = account_ip_failures
            row.last_ip = ip_address[:45]
            row.last_username = (username_raw or "")[:150]
            current = _active_lock(row)
            if current is None:
                # Noch keine (oder keine mehr) aktive Sperre → eine Stufe höher.
                row.level = row.level + 1
                row.locked_until = now + timedelta(minutes=_duration_for_level(row.level))
                newly_locked_account = True
                active = _active_lock(row)
                logger.warning(
                    "Login gesperrt: Konto '%s' von IP %s (Stufe %s, bis %s)",
                    username_key, ip_address, row.level, row.locked_until,
                )
            else:
                active = current

        # --- IP ---
        if ip_failures >= settings.login_ip_max_failures:
            row = await _get_or_create_lockout(db, SCOPE_IP, ip_address[:45])
            row.failed_count = ip_failures
            row.last_ip = ip_address[:45]
            row.last_username = (username_raw or "")[:150]
            current = _active_lock(row)
            if current is None:
                row.level = row.level + 1
                row.locked_until = now + timedelta(minutes=_duration_for_level(row.level))
                logger.warning(
                    "Login gesperrt: IP %s (Stufe %s, bis %s)",
                    ip_address, row.level, row.locked_until,
                )
                if active is None:
                    active = _active_lock(row)
            elif active is None:
                active = current

        await db.commit()

    return FailureOutcome(
        locked=active is not None,
        lock=active,
        account_ip_failures=account_ip_failures,
        ip_failures=ip_failures,
        newly_locked_account=newly_locked_account,
    )


async def record_success(
    username_raw: str,
    ip_address: str,
    user_agent: str | None,
    user_id: int,
) -> int:
    """Erfolgreiche Anmeldung protokollieren und Zähler zurücksetzen.

    Liefert die Anzahl der Fehlversuche gegen dieses Konto **seit der letzten
    erfolgreichen Anmeldung** — Grundlage für den Hinweis „es gab N
    fehlgeschlagene Versuche, seit du zuletzt hier warst".
    """
    username_key = normalize_username(username_raw)
    ip_address = ip_key(ip_address)
    now = _utcnow()

    factory = get_async_session_factory()
    async with factory() as db:
        # Zeitpunkt der vorherigen erfolgreichen Anmeldung (vor dieser hier).
        since = await _last_success_at(db, username_key=username_key)

        count_query = select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.username_key == username_key,
            LoginAttempt.reason != REASON_SUCCESS,
        )
        if since is not None:
            count_query = count_query.where(LoginAttempt.created_at > since)
        failures_since = int((await db.execute(count_query)).scalar() or 0)

        db.add(
            LoginAttempt(
                username_key=username_key,
                username_raw=username_raw[:150],
                user_id=user_id,
                ip_address=ip_address[:45],
                user_agent=(user_agent or None) and user_agent[:300],
                reason=REASON_SUCCESS,
                created_at=now,
            )
        )

        # Konto+IP-Sperre dieser Adresse vollständig zurücksetzen — inklusive
        # Eskalationsstufe. Wer das richtige Passwort kennt, soll nicht wegen
        # einer alten Stufe beim nächsten Vertipper sofort eine 24-Stunden-Sperre
        # kassieren. Die Sperren anderer Adressen bleiben stehen: dass sich der
        # echte Nutzer von hier anmeldet, entlastet keinen Angreifer dort.
        # Die Alt-Zeile je Benutzername (vor S11) gilt nicht mehr, wird aber mit
        # aufgeräumt, damit sie nicht als aktive Sperre im Admin-Panel steht.
        for scope, key in (
            (SCOPE_ACCOUNT_IP, _account_ip_key(username_key, ip_address)),
            (SCOPE_ACCOUNT, username_key),
        ):
            row = await _get_lockout(db, scope, key)
            if row is not None:
                row.level = 0
                row.failed_count = 0
                row.locked_until = None

        # Die IP-Sperre bleibt bewusst stehen: ein erfolgreicher Login sagt
        # nichts darüber aus, ob von derselben IP noch andere Konten
        # durchprobiert werden.

        await db.commit()

    return failures_since


async def unlock(scope: str, key: str) -> bool:
    """Sperre aufheben (Super-Admin). True, wenn eine Zeile betroffen war."""
    factory = get_async_session_factory()
    async with factory() as db:
        row = await _get_lockout(db, scope, key)
        if row is None:
            return False
        row.level = 0
        row.failed_count = 0
        row.locked_until = None
        await db.commit()
        return True


async def purge_old_attempts(retention_days: int | None = None) -> int:
    """Alte Versuche löschen. Liefert die Anzahl entfernter Zeilen.

    Ohne das wächst `login_attempts` bei einem längeren Angriff unbegrenzt.
    """
    days = retention_days if retention_days is not None else settings.login_attempt_retention_days
    if days <= 0:
        return 0
    cutoff = _utcnow() - timedelta(days=days)
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            delete(LoginAttempt).where(LoginAttempt.created_at < cutoff)
        )
        await db.commit()
        return int(result.rowcount or 0)


# --- Aufräum-Task ---------------------------------------------------------
# Ohne Aufräumen wächst `login_attempts` bei einem länger laufenden Angriff
# unbegrenzt — genau die Situation, in der die Tabelle am schnellsten wächst.
_CLEANUP_INTERVAL_SECONDS = 24 * 3600
_cleanup_task = None


async def _cleanup_loop() -> None:
    import asyncio

    logger.info(
        "Login-Attempt-Aufräumen gestartet (Aufbewahrung %d Tage)",
        settings.login_attempt_retention_days,
    )
    # Start entzerren: DB und die übrigen Hintergrund-Tasks zuerst hochfahren.
    await asyncio.sleep(180)
    while True:
        try:
            removed = await purge_old_attempts()
            if removed:
                logger.info("Login-Attempts aufgeräumt: %d Zeilen entfernt", removed)
        except Exception:
            logger.exception("Login-Attempt-Aufräumen fehlgeschlagen")
        await asyncio.sleep(_CLEANUP_INTERVAL_SECONDS)


def start_login_attempt_cleanup() -> None:
    """Aufräum-Task starten (einmalig im Lifespan aufrufen)."""
    import asyncio

    global _cleanup_task
    if _cleanup_task is None or _cleanup_task.done():
        _cleanup_task = asyncio.create_task(_cleanup_loop())


async def find_user_for_alert(username_key: str) -> User | None:
    """Konto zu einem Sperrschlüssel finden — für die Benachrichtigung.

    Liefert `None`, wenn es den Benutzernamen nicht gibt (dann ist niemand zu
    warnen; die Sperre gilt trotzdem, siehe Modulkopf).
    """
    factory = get_async_session_factory()
    async with factory() as db:
        result = await db.execute(
            select(User).where(func.lower(User.username) == username_key)
        )
        return result.scalar_one_or_none()
