"""Modelle für Brute-Force-Schutz: Fehlversuche und Sperren.

Warum eine eigene Tabelle statt `ActivityLog`?
`ActivityLog.user_id` ist `NOT NULL` mit FK auf `users.id` — genau die
interessantesten Fehlversuche (Angriff auf einen Benutzernamen, den es gar
nicht gibt) ließen sich dort nicht ablegen. `LoginAttempt` speichert deshalb
den **eingegebenen Zeichenkette** als Schlüssel und verknüpft die User-ID nur
optional.

Aus demselben Grund wird auch pro Zeichenkette gesperrt und nicht pro User-ID:
Ein nicht existenter Benutzername läuft nach denselben Regeln in eine Sperre
wie ein echter. Damit bleibt die Antwort für beide Fälle identisch und die
Sperrmeldung verrät nicht, ob ein Konto existiert (Enumeration-Härtung A2 vom
2026-07-16 bleibt intakt).
"""

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LoginAttempt(Base):
    """Ein einzelner fehlgeschlagener (oder erfolgreicher) Anmeldeversuch."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        # Die drei Zugriffsmuster: Zählung pro Konto, Zählung pro IP und die
        # chronologische Liste im Admin-Panel.
        Index("idx_login_attempt_username", "username_key", "created_at"),
        Index("idx_login_attempt_ip", "ip_address", "created_at"),
        Index("idx_login_attempt_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # Normalisierte Form (kleingeschrieben, getrimmt) — Zähl- und Sperrschlüssel.
    username_key: Mapped[str] = mapped_column(String(150), nullable=False)
    # Eingabe wie getippt, nur für die Anzeige im Admin-Panel.
    username_raw: Mapped[str] = mapped_column(String(150), nullable=False)

    # Nur gesetzt, wenn es das Konto wirklich gibt. `SET NULL`, damit das
    # Löschen eines Kontos die Sicherheitshistorie nicht mitreißt.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    ip_address: Mapped[str] = mapped_column(String(45), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)

    # Warum der Versuch scheiterte — siehe services/login_guard.FailureReason.
    reason: Mapped[str] = mapped_column(String(30), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class LoginLockout(Base):
    """Aktive oder abgelaufene Sperre für ein Konto bzw. eine IP.

    Die Zeile bleibt nach Ablauf der Sperre bestehen: `level` ist die
    Eskalationsstufe, die beim nächsten Verstoß weiterzählt. Erst ein
    erfolgreicher Login (bzw. das Entsperren durch einen Super-Admin) setzt
    sie zurück.
    """

    __tablename__ = "login_lockouts"
    __table_args__ = (
        UniqueConstraint("scope", "lock_key", name="uq_login_lockout_scope_key"),
        Index("idx_login_lockout_until", "locked_until"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # "account_ip" (Schlüssel = `benutzername|ip`), "ip" oder — nur noch als
    # Alt-Zeile aus der Zeit vor S11, nicht mehr durchgesetzt — "account"
    # (Schlüssel = normalisierter Benutzername).
    scope: Mapped[str] = mapped_column(String(10), nullable=False)
    lock_key: Mapped[str] = mapped_column(String(150), nullable=False)

    # Eskalationsstufe: 1 = erste Sperre. Bestimmt die Sperrdauer.
    level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Fehlversuche seit der letzten Sperre bzw. dem letzten Reset.
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # NULL = keine aktive Sperre (aber ggf. eine Eskalationsstufe im Gedächtnis).
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Kontext der letzten Sperre — im Admin-Panel nützlich.
    last_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    last_username: Mapped[str | None] = mapped_column(String(150), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
