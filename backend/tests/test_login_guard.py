"""Login-Sperre je Konto und IP, kontoweite Verzögerung (S11).

Bis S11 sperrten fünf falsche Passwörter den Benutzernamen für alle Adressen —
jeder konnte so ohne Zugangsdaten den Super-Admin aussperren, eskalierend bis
24 Stunden. Jetzt sperrt ein Angreifer nur seine eigene Adresse aus; kontoweit
wird die Antwort auf Fehlversuche nur noch verzögert.

Die Client-IP kommt über `X-Forwarded-For` (`trusted_proxy_hops = 1`: der
rechte Eintrag gilt).
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select, update

from app.models.base import get_async_session_factory, get_engine
from app.models.login_security import LoginLockout
from app.models.notification import Notification
from app.services import login_guard, security_alerts
from tests.conftest import make_user, session_headers

PASSWORT = "passwort-egal"  # setzt make_user
FALSCH = "ein-falsches-passwort"
ANGREIFER = "203.0.113.1"
ADMIN_IP = "198.51.100.7"


async def _login(client, username: str, password: str, ip: str):
    return await client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"X-Forwarded-For": ip},
    )


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """`asyncio.sleep` neutralisieren und die verlangten Wartezeiten mitschreiben."""
    calls: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay, result=None):
        calls.append(delay)
        await real_sleep(0)
        return result

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return calls


@pytest.fixture
def ausgeliehene_verbindungen():
    """Zählt die DB-Verbindungen, die gerade aus dem Pool ausgeliehen sind."""
    pool = get_engine().sync_engine.pool
    stand = {"offen": 0}

    def ausleihen(*_):
        stand["offen"] += 1

    def zurueckgeben(*_):
        stand["offen"] -= 1

    event.listen(pool, "checkout", ausleihen)
    event.listen(pool, "checkin", zurueckgeben)
    yield stand
    event.remove(pool, "checkout", ausleihen)
    event.remove(pool, "checkin", zurueckgeben)


async def _sperre(scope: str, key: str) -> LoginLockout | None:
    """Sperr-Zeile frisch aus der DB lesen (eigene Session, kein Identity-Cache)."""
    factory = get_async_session_factory()
    async with factory() as session:
        result = await session.execute(
            select(LoginLockout).where(
                LoginLockout.scope == scope, LoginLockout.lock_key == key
            )
        )
        return result.scalar_one_or_none()


async def _sperre_ablaufen_lassen(scope: str, key: str) -> None:
    factory = get_async_session_factory()
    async with factory() as session:
        await session.execute(
            update(LoginLockout)
            .where(LoginLockout.scope == scope, LoginLockout.lock_key == key)
            .values(locked_until=datetime.now(timezone.utc) - timedelta(minutes=1))
        )
        await session.commit()


async def test_failures_lock_only_that_ip_for_the_account(client, db, sleeps):
    await make_user(db, "admin", global_role="super_admin")

    for _ in range(5):
        r = await _login(client, "admin", FALSCH, ANGREIFER)
        assert r.status_code == 401, r.text

    # Von der Adresse des Angreifers ist Schluss — auch mit dem richtigen Passwort.
    r = await _login(client, "admin", PASSWORT, ANGREIFER)
    assert r.status_code == 429, r.text
    assert r.json()["error"]["code"] == "LOGIN_LOCKED"

    # Der echte Admin kommt von seiner eigenen Adresse weiter hinein ...
    r = await _login(client, "admin", PASSWORT, ADMIN_IP)
    assert r.status_code == 200, r.text

    # ... und seine Anmeldung hebt die Sperre der fremden Adresse nicht auf.
    r = await _login(client, "admin", PASSWORT, ANGREIFER)
    assert r.status_code == 429, r.text


async def test_account_wide_failures_add_delay(client, db, sleeps):
    """Ab der Schwelle wartet JEDER Versuch vor der Passwortprüfung (I6) — auch der richtige.

    Wartete nur die Antwort auf einen Fehlversuch, bräche ein Angreifer nach der
    Laufzeit eines erfolgreichen Logins ab und zahlte die Wartezeit nie.
    """
    await make_user(db, "admin", global_role="super_admin")

    for i in range(7):
        r = await _login(client, "admin", FALSCH, f"192.0.2.{i + 1}")
        assert r.status_code == 401, r.text

    # Gezählt wird vor dem Versuch: der 6. wartet 1 s, der 7. wartet 2 s.
    assert sleeps == [1.0, 2.0]
    assert await login_guard.account_delay_seconds("admin") == 3.0

    # Auch die erfolgreiche Anmeldung wartet, solange die Verzögerung aktiv ist …
    r = await _login(client, "admin", PASSWORT, ADMIN_IP)
    assert r.status_code == 200, r.text
    assert sleeps == [1.0, 2.0, 3.0]
    # … und setzt den Kontozähler nicht zurück: reines Zeitfenster.
    assert await login_guard.account_delay_seconds("admin") == 3.0


async def test_locked_attempts_do_not_raise_account_delay(client, db, sleeps):
    """I6: Versuche gegen eine aktive Sperre zählen nicht für die kontoweite Verzögerung.

    Sonst hielte eine einzige gesperrte IP, die weiter anklopft (ohne je einen
    bcrypt-Durchlauf zu kosten), jede Anmeldung des Inhabers dauerhaft bei +10 s.
    Die 429-Antworten selbst warten nicht.
    """
    await make_user(db, "admin", global_role="super_admin")
    for _ in range(5):
        r = await _login(client, "admin", FALSCH, ANGREIFER)
        assert r.status_code == 401, r.text
    for _ in range(20):
        r = await _login(client, "admin", FALSCH, ANGREIFER)
        assert r.status_code == 429, r.text

    assert await login_guard.account_delay_seconds("admin") == 1.0
    assert sleeps == []


async def test_delay_holds_no_db_connection(
    client, db, monkeypatch, ausgeliehene_verbindungen
):
    """Während der Wartezeit hält der Login keine Verbindung aus dem Pool.

    Sonst legten ein paar parallele Anmeldungen — jede bis zu zehn Sekunden
    lang — den Pool und damit das ganze Panel lahm. Gewartet wird vor dem ersten
    Zugriff der Request-Session; das gilt für Fehlversuche wie für Erfolge.
    """
    await make_user(db, "admin", global_role="super_admin")
    await db.close()  # die Fixture-Session gibt ihre Verbindung zurück
    beim_warten: list[int] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay, result=None):
        if delay > 0:
            beim_warten.append(ausgeliehene_verbindungen["offen"])
        await real_sleep(0)
        return result

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    for i in range(6):
        r = await _login(client, "admin", FALSCH, f"192.0.2.{i + 1}")
        assert r.status_code == 401, r.text
    assert beim_warten == [0]  # vor dem 6. Fehlversuch

    r = await _login(client, "admin", PASSWORT, ADMIN_IP)
    assert r.status_code == 200, r.text
    assert beim_warten == [0, 0]  # … und vor dem Erfolg


async def test_ipv6_addresses_of_one_64_share_the_lock(client, db, sleeps):
    """I7: Fünf Fehlversuche von fünf Adressen desselben /64 sperren das ganze Netz.

    Je Adresse gezählt, bekäme ein Angreifer mit einem /64 für jede Adresse
    fünf frische Versuche — die Konto+IP-Sperre liefe ins Leere.
    """
    await make_user(db, "admin", global_role="super_admin")
    for i in range(5):
        r = await _login(client, "admin", FALSCH, f"2001:db8:1:2::{i + 1}")
        assert r.status_code == 401, r.text

    r = await _login(client, "admin", PASSWORT, "2001:db8:1:2:ffff::99")
    assert r.status_code == 429, r.text
    assert await _sperre(login_guard.SCOPE_ACCOUNT_IP, "admin|2001:db8:1:2::/64") is not None

    # Ein anderes /64 ist nicht betroffen.
    r = await _login(client, "admin", PASSWORT, "2001:db8:1:3::1")
    assert r.status_code == 200, r.text


async def test_ip_lock_still_applies(client, db):
    await make_user(db, "admin", global_role="super_admin")

    # Passwort-Spraying: viele Namen, je ein Versuch, alles von einer Adresse.
    for i in range(20):
        r = await _login(client, f"spray{i:02d}", FALSCH, ANGREIFER)
        assert r.status_code == 401, r.text

    r = await _login(client, "admin", PASSWORT, ANGREIFER)
    assert r.status_code == 429, r.text
    assert r.json()["error"]["code"] == "LOGIN_LOCKED"

    r = await _login(client, "admin", PASSWORT, ADMIN_IP)
    assert r.status_code == 200, r.text


async def test_account_delay_grows_per_failure_and_is_capped():
    adressen = (f"192.0.2.{n}" for n in range(1, 255))

    async def fehlversuche(anzahl: int) -> None:
        for _ in range(anzahl):
            await login_guard.record_failure(
                "admin", next(adressen), None, login_guard.REASON_BAD_PASSWORD
            )

    await fehlversuche(4)
    assert await login_guard.account_delay_seconds("admin") == 0.0
    await fehlversuche(1)
    assert await login_guard.account_delay_seconds("admin") == 1.0
    await fehlversuche(9)
    assert await login_guard.account_delay_seconds("admin") == 10.0
    await fehlversuche(6)
    assert await login_guard.account_delay_seconds("Admin ") == 10.0


async def test_new_account_ip_lock_alerts_owner_once(client, db, sleeps, monkeypatch):
    await make_user(db, "admin", global_role="super_admin")
    alerts: list[dict] = []
    monkeypatch.setattr(
        security_alerts,
        "alert_account_locked",
        lambda **kwargs: alerts.append({**kwargs, "username": kwargs["user"].username}),
    )

    for _ in range(4):
        await _login(client, "admin", FALSCH, ANGREIFER)
    assert alerts == []

    r = await _login(client, "admin", FALSCH, ANGREIFER)  # der fünfte setzt die Sperre
    assert r.status_code == 401, r.text
    assert len(alerts) == 1
    assert alerts[0]["username"] == "admin"
    assert alerts[0]["ip_address"] == ANGREIFER
    assert alerts[0]["failure_count"] == 5

    # Weitere Versuche während der Sperre lösen keine neue Warnung aus.
    r = await _login(client, "admin", FALSCH, ANGREIFER)
    assert r.status_code == 429, r.text
    assert len(alerts) == 1


async def _warnungen_zustellen() -> None:
    """Die Zustellung der Warnungen (Hintergrund-Tasks) abwarten."""
    offen = list(security_alerts._background_tasks)
    if offen:
        await asyncio.gather(*offen)


async def _sperr_meldungen(db) -> list[Notification]:
    await db.commit()  # neuer Snapshot, sieht die Commits der App
    result = await db.execute(
        select(Notification)
        .where(Notification.type == security_alerts.NOTIFICATION_TYPE_LOCKED)
        .order_by(Notification.id)
    )
    return list(result.scalars())


async def test_lock_alert_at_most_once_per_account_and_window(client, db, sleeps, monkeypatch):
    """I5: Sperren von K Angreifer-Adressen ergeben eine Warnung je Konto und Zeitfenster.

    Vorher löste jede neue Konto+IP-Sperre Panel-Meldung, Discord-DM und Mail
    aus — ein verteilter Angriff wurde so selbst zur Belästigung. Der Text sagte
    außerdem „Konto gesperrt“, gesperrt ist aber nur die Anmeldung von der Adresse.
    """
    await make_user(db, "admin", global_role="super_admin")
    mails: list[str] = []

    async def mail_fake(to_address, subject, body):
        mails.append(body)
        return True

    monkeypatch.setattr(security_alerts, "send_mail", mail_fake)

    async def sperren(ip: str) -> None:
        for _ in range(5):
            r = await _login(client, "admin", FALSCH, ip)
            assert r.status_code == 401, r.text
        await _warnungen_zustellen()

    for ip in (ANGREIFER, "203.0.113.2", "203.0.113.3"):
        await sperren(ip)

    meldungen = await _sperr_meldungen(db)
    assert len(meldungen) == 1 and len(mails) == 1
    text = meldungen[0].message
    assert f"Nach 5 fehlgeschlagenen Anmeldeversuchen von der IP-Adresse {ANGREIFER}" in text
    assert "sind Anmeldungen für dein Konto von dieser Adresse für 5 Minuten gesperrt" in text
    assert "Konto wurde" not in text and "Konto vorübergehend gesperrt" not in meldungen[0].title

    # Ist das Zeitfenster vorbei, warnt die nächste Sperre wieder.
    meldungen[0].created_at = datetime.now(timezone.utc) - timedelta(minutes=16)
    await db.commit()
    await sperren("203.0.113.4")
    assert len(await _sperr_meldungen(db)) == 2 and len(mails) == 2


async def test_success_resets_account_ip_lock(client, db, sleeps):
    await make_user(db, "admin", global_role="super_admin")
    key = f"admin|{ANGREIFER}"

    for _ in range(5):
        await _login(client, "admin", FALSCH, ANGREIFER)
    sperre = await _sperre(login_guard.SCOPE_ACCOUNT_IP, key)
    assert sperre is not None and sperre.level == 1

    # Die Sperre läuft ab, die Eskalationsstufe bleibt bis zum nächsten Erfolg stehen.
    await _sperre_ablaufen_lassen(login_guard.SCOPE_ACCOUNT_IP, key)
    r = await _login(client, "admin", PASSWORT, ANGREIFER)
    assert r.status_code == 200, r.text

    sperre = await _sperre(login_guard.SCOPE_ACCOUNT_IP, key)
    assert (sperre.level, sperre.failed_count, sperre.locked_until) == (0, 0, None)

    # Auch die Zählung beginnt neu: ein Vertipper danach sperrt nicht sofort wieder.
    r = await _login(client, "admin", FALSCH, ANGREIFER)
    assert r.status_code == 401, r.text
    r = await _login(client, "admin", PASSWORT, ANGREIFER)
    assert r.status_code == 200, r.text


async def test_legacy_account_lock_is_no_longer_enforced(client, db):
    await make_user(db, "admin", global_role="super_admin")
    # Zeile aus der Zeit vor S11: Sperre allein auf den Benutzernamen.
    db.add(
        LoginLockout(
            scope=login_guard.SCOPE_ACCOUNT,
            lock_key="admin",
            level=4,
            failed_count=5,
            locked_until=datetime.now(timezone.utc) + timedelta(hours=24),
        )
    )
    await db.commit()

    r = await _login(client, "admin", PASSWORT, ADMIN_IP)
    assert r.status_code == 200, r.text


async def test_admin_lists_and_unlocks_account_ip_and_legacy_locks(client, db, sleeps):
    chef = await make_user(db, "chef", global_role="super_admin")
    await make_user(db, "opfer")
    db.add(
        LoginLockout(
            scope=login_guard.SCOPE_ACCOUNT,
            lock_key="opfer",
            level=1,
            failed_count=5,
            locked_until=datetime.now(timezone.utc) + timedelta(hours=1),
        )
    )
    await db.commit()

    for _ in range(5):
        r = await _login(client, "opfer", FALSCH, ANGREIFER)
        assert r.status_code == 401, r.text

    r = await client.get("/api/admin/security/lockouts", headers=session_headers(chef))
    assert r.status_code == 200, r.text
    sperren = {(item["scope"], item["key"]) for item in r.json()["items"]}
    assert sperren == {("account", "opfer"), ("account_ip", f"opfer|{ANGREIFER}")}

    for scope, key in sperren:
        r = await client.post(
            "/api/admin/security/unlock",
            json={"scope": scope, "key": key},
            headers=session_headers(chef),
        )
        assert r.status_code == 200, r.text

    assert await login_guard.check_lockout("opfer", ANGREIFER) is None
    r = await _login(client, "opfer", PASSWORT, ANGREIFER)
    assert r.status_code == 200, r.text
