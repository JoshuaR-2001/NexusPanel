"""Ticket-Kommentar-Schemas."""

from datetime import datetime

from pydantic import BaseModel, field_validator

from app.schemas.ticket import check_text_bytes


class TicketCommentCreate(BaseModel):
    """Neuen Kommentar erstellen."""

    content: str

    @field_validator("content")
    @classmethod
    def _pruefe_inhalt(cls, v: str) -> str:
        # `models.TicketComment.content` ist TEXT — dieselbe Byte-Grenze wie
        # bei der Ticket-Beschreibung, siehe Modulkopf von `schemas/ticket.py`.
        return check_text_bytes(v, "Der Kommentar")


class TicketCommentResponse(BaseModel):
    """Kommentar-Antwort mit allen Feldern."""

    id: int
    ticket_id: int
    user_id: int
    content: str
    is_admin: bool
    created_at: datetime
    username: str | None = None

    model_config = {"from_attributes": True}
