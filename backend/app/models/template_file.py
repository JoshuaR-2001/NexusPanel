"""Dateien eines Template-Bundles (Scripts, Seed-Dateien, Doku).

Ein Template ist ein kleines Repository: die Config liegt als Spalten in
``org_templates``, die zugehörigen Dateien hier. Damit bleibt die DB
Source-of-Truth (ADR 0002) — auch für Org-Templates, die per ZIP
importiert wurden und nirgends auf Disk existieren.

Inhalte sind immer UTF-8-Text (siehe ``services/template_bundle.py``),
deshalb ``Text`` und keine Blobs.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TemplateFile(Base):
    __tablename__ = "template_files"
    __table_args__ = (
        # Ein Pfad existiert pro Template genau einmal.
        UniqueConstraint("template_id", "path", name="uq_template_file_path"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    template_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("org_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Relativer Bundle-Pfad, z. B. "scripts/start.sh". Normalisiert und
    # gegen Traversal geprüft (template_bundle.normalize_path).
    path: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
