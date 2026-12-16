"""Ticket-Schemas für Fehlerberichte und Support-Anfragen.

**Längenbehandlung (seit 2026-07-26).** Vorher hatte keins der Textfelder eine
Grenze, obwohl die Spalten welche haben. MySQL läuft mit `STRICT_TRANS_TABLES`
und quittiert Überlänge deshalb nicht mit stillem Abschneiden, sondern mit
`DataError 1406` — der als **HTTP 500** beim Nutzer ankam. Ein zu langer Titel
reichte dafür aus.

Zwei bewusst unterschiedliche Strategien:

- **Kurze Metafelder werden gekürzt** (`title`, `page_url`, `browser_info`).
  Ein Ticket ist ein Hilferuf; es soll ankommen, auch wenn die Überschrift zu
  lang geraten ist. `correlation_id` machte das im Endpunkt schon immer so.
- **Lange Fließtexte werden abgelehnt** (`description`, `admin_comment`).
  Hier wäre stilles Kürzen schädlich: der abgeschnittene Teil ist genau der
  Inhalt, den jemand mitteilen wollte.

Die Grenze für TEXT-Spalten wird in **Bytes** geprüft, nicht in Zeichen —
MySQL-TEXT fasst 65 535 Bytes, und ein Emoji belegt in utf8mb4 vier davon.
Ein reines Zeichenlimit würde 20 000 Emojis durchlassen und exakt denselben
500er erzeugen.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, field_validator

from app.models.ticket import TicketKind, TicketLevel, TicketStatus, TicketPriority

# Spaltengrenzen aus `models/ticket.py` — hier gespiegelt, damit die Schicht,
# die den Wert entgegennimmt, ihn auch prüfen kann. Bei einer Migration beide
# Stellen anfassen.
TITLE_MAX = 200          # models.Ticket.title  = String(200)
PAGE_URL_MAX = 500       # models.Ticket.page_url = String(500)
BROWSER_INFO_MAX = 200   # models.Ticket.browser_info = String(200)
TEXT_MAX_BYTES = 65_535  # MySQL TEXT, in BYTES


def truncate(value: str | None, limit: int) -> str | None:
    """Zu lange Werte auf `limit` Zeichen kürzen (VARCHAR zählt Zeichen)."""
    if value is None:
        return None
    return value[:limit]


def check_text_bytes(value: str | None, feld: str) -> str | None:
    """Sicherstellen, dass der Text in eine TEXT-Spalte passt.

    Wirft `ValueError` → FastAPI macht daraus eine 422 mit lesbarer Meldung,
    statt die Datenbank in einen 500er laufen zu lassen.
    """
    if value is None:
        return None
    laenge = len(value.encode("utf-8"))
    if laenge > TEXT_MAX_BYTES:
        raise ValueError(
            f"{feld} ist zu lang ({laenge} Bytes). "
            f"Erlaubt sind {TEXT_MAX_BYTES} Bytes — bei Umlauten und Emojis "
            f"entspricht das entsprechend weniger Zeichen. "
            f"Bitte den Text kürzen oder umfangreiche Logs anhängen."
        )
    return value


class TicketCreate(BaseModel):
    """Neues Ticket erstellen."""

    title: str
    description: str
    org_id: int | None = None
    correlation_id: str | None = None
    page_url: str | None = None
    browser_info: str | None = None
    logs: list[dict[str, Any]] | None = None  # Client-seitige Logs
    priority: TicketPriority | None = None
    kind: TicketKind | None = None

    @field_validator("title")
    @classmethod
    def _kuerze_titel(cls, v: str) -> str:
        return v[:TITLE_MAX]

    @field_validator("page_url")
    @classmethod
    def _kuerze_page_url(cls, v: str | None) -> str | None:
        return truncate(v, PAGE_URL_MAX)

    @field_validator("browser_info")
    @classmethod
    def _kuerze_browser_info(cls, v: str | None) -> str | None:
        return truncate(v, BROWSER_INFO_MAX)

    @field_validator("description")
    @classmethod
    def _pruefe_beschreibung(cls, v: str) -> str:
        return check_text_bytes(v, "Die Beschreibung")


class TicketListItem(BaseModel):
    """Ticket in der Liste — alle Felder außer dem Log-Anhang (`logs_json`),
    den nur die Einzelansicht zeigt."""

    id: int
    user_id: int | None
    org_id: int | None
    title: str
    description: str
    correlation_id: str | None
    page_url: str | None
    browser_info: str | None
    status: TicketStatus
    priority: TicketPriority
    kind: TicketKind
    level: TicketLevel
    admin_comment: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TicketResponse(TicketListItem):
    """Ticket-Antwort mit allen Feldern."""

    logs_json: str | None


class TicketUpdate(BaseModel):
    """Ticket aktualisieren (allgemeine Felder)."""

    title: str | None = None
    description: str | None = None
    priority: TicketPriority | None = None

    @field_validator("title")
    @classmethod
    def _kuerze_titel(cls, v: str | None) -> str | None:
        return truncate(v, TITLE_MAX)

    @field_validator("description")
    @classmethod
    def _pruefe_beschreibung(cls, v: str | None) -> str | None:
        return check_text_bytes(v, "Die Beschreibung")


class TicketStatusUpdate(BaseModel):
    """Ticket-Status aktualisieren (nur Admin)."""

    status: TicketStatus
    admin_comment: str | None = None
    priority: TicketPriority | None = None

    @field_validator("admin_comment")
    @classmethod
    def _pruefe_kommentar(cls, v: str | None) -> str | None:
        return check_text_bytes(v, "Der Admin-Kommentar")


class TicketLevelUpdate(BaseModel):
    """Zuständigkeits-Ebene ändern (Eskalation an Betreiber bzw. zurück)."""

    level: TicketLevel


class TicketsListResponse(BaseModel):
    """Paginierte Ticket-Liste."""

    tickets: list[TicketListItem]
    total: int
    limit: int
    offset: int
