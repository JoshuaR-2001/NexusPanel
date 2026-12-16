"""Org-spezifische Game-Server-Templates."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrgTemplate(Base):
    """Service-Templates.

    Drei Sichtbarkeiten:
    - ``visibility='system'`` (org_id IS NULL): von Super-Admin oder
      YAML-Seed gepflegte Standardvorlagen, in jeder Org sichtbar.
    - ``visibility='private'`` (org_id gesetzt): nur in der erstellenden
      Org sichtbar.
    - ``visibility='public'`` (org_id gesetzt): Marketplace — sichtbar
      in allen Orgs, aber bei Verwendung in die Ziel-Org kopiert.

    Phase 1 erweitert das ursprüngliche Stub-Modell um die Felder, die
    der Template-Builder (ADR 0002) braucht. Alle neuen Felder sind
    nullable, damit der Bestand ohne Datenmigration weiterläuft.
    """

    __tablename__ = "org_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )

    # Identität
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    icon: Mapped[str | None] = mapped_column(String(120), nullable=True)
    visibility: Mapped[str] = mapped_column(String(20), nullable=False, default="private")
    beta: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Image / Build
    image: Mapped[str] = mapped_column(String(300), nullable=False)
    image_source: Mapped[str] = mapped_column(String(20), nullable=False, default="registry")
    dockerfile: Mapped[str | None] = mapped_column(Text, nullable=True)
    build_context_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    built_image_tag: Mapped[str | None] = mapped_column(String(300), nullable=True)

    # Netzwerk
    routing: Mapped[str] = mapped_column(String(10), default="tcp")
    default_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ports: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Container-Defaults
    environment: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    config_fields: Mapped[list | None] = mapped_column(JSON, nullable=True)
    volumes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    files_root: Mapped[str | None] = mapped_column(String(300), nullable=True)
    command_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bundle-Pfad des Startscripts (z. B. "scripts/start.sh"). Wird beim
    # Seed/Import zu ``command_template`` aufgelöst — die Laufzeit liest
    # weiterhin ausschließlich ``command_template``. Das Feld existiert,
    # damit ein Export das Bundle originalgetreu zurückgibt.
    command_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    run_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # GUI-Builder
    tabs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    actions: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Spielspezifisch (Backwards-Compat zu YAML)
    rcon: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    player_list_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    console_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    mods_enabled: Mapped[bool] = mapped_column(default=False)
    mods_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Lifecycle
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
