"""Modelle für den Python-Runner-Template.

Drei Tabellen, alle 1:N an `servers` gekoppelt:
- runner_files   : Code-Dateien (Source-of-Truth, werden ins Volume synchronisiert)
- runner_envs    : Environment-Variablen (Key/Value, optional als Secret markiert)
- runner_configs : 1:1 Konfiguration (Entrypoint, Mode, Restart-Policy, Port, Subdomain-Random-Anteil)

Hinweis: `Server.game_config` (JSON) wird vom Runner-Template NICHT verwendet —
die Daten leben sauber in eigenen Tabellen, damit der Runner unabhängig von den
Game-Server-Templates weiterentwickelt werden kann.
"""

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunnerFile(Base):
    """Eine Code-Datei eines Python-Runner-Servers.

    Source-of-Truth: DB. Beim "Apply" werden alle aktivierten Dateien
    ins Container-Volume `/app/` geschrieben; deaktivierte Dateien werden
    nicht synchronisiert (existieren nur im Editor).

    Reservierter Dateiname `requirements.txt` wird beim Start automatisch
    via `pip install` verarbeitet (siehe services/runner.py).
    """

    __tablename__ = "runner_files"
    __table_args__ = (
        UniqueConstraint("server_id", "name", name="uq_runner_files_server_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    server_id: Mapped[int] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)  # z.B. "main.py", "helper.py", "requirements.txt"
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class RunnerEnv(Base):
    """Environment-Variable eines Python-Runner-Servers.

    `is_secret=True` ⇒ im Frontend maskiert (Auge-Toggle).
    Verschlüsselung-at-Rest: vorerst nicht (analog zu RCON-Encryption-Key
    wäre das ein separater Schritt). Im Backend werden Secrets normal als
    Text gespeichert, im API-Response wird der Wert ausgeblendet, außer
    wenn der User explizit anfragt.
    """

    __tablename__ = "runner_envs"
    __table_args__ = (
        UniqueConstraint("server_id", "key", name="uq_runner_envs_server_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    server_id: Mapped[int] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class RunnerConfig(Base):
    """1:1 Konfiguration eines Python-Runner-Servers.

    `webhook_subdomain_token` ist der Random-Anteil der Subdomain
    (z.B. "a7f3"); die volle Domain wird als `<token>.<servicename>.<base-domain>`
    zusammengesetzt — der Servicename steht bereits in `Server.name`.
    Token wird beim Erstellen einmal generiert und nicht mehr geändert.
    """

    __tablename__ = "runner_configs"
    __table_args__ = (
        UniqueConstraint("server_id", name="uq_runner_configs_server"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    server_id: Mapped[int] = mapped_column(
        ForeignKey("servers.id", ondelete="CASCADE"), nullable=False, index=True
    )

    entrypoint: Mapped[str] = mapped_column(String(255), default="main.py", nullable=False)
    run_mode: Mapped[str] = mapped_column(String(20), default="daemon", nullable=False)  # daemon | oneshot
    auto_restart: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    webhook_port: Mapped[int] = mapped_column(Integer, default=8000, nullable=False)
    pip_install: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    webhook_subdomain_token: Mapped[str] = mapped_column(String(32), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
