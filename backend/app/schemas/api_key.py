"""Schemas für eingeschränkte API-Schlüssel."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Reihenfolge = Anzeige-Reihenfolge in Antworten.
SCOPE_ORDER: tuple[str, ...] = ("lesen", "aktionen", "erstellen", "rcon", "backup")

ScopeName = Literal["lesen", "aktionen", "erstellen", "rcon", "backup"]


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    scopes: list[ScopeName] = Field(..., min_length=1)
    org_ids: list[int] = Field(..., min_length=1, max_length=50)
    # None = läuft nicht ab. Für Agenten auf dem eigenen Server ist das der
    # Normalfall; widerrufen lässt sich jederzeit.
    expires_in_days: int | None = Field(None, ge=1, le=3650)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name darf nicht leer sein")
        return value

    @field_validator("scopes")
    @classmethod
    def _canonical_scopes(cls, value: list[str]) -> list[str]:
        return [s for s in SCOPE_ORDER if s in set(value)]

    @field_validator("org_ids")
    @classmethod
    def _unique_orgs(cls, value: list[int]) -> list[int]:
        if any(org_id <= 0 for org_id in value):
            raise ValueError("Ungültige Organisations-ID")
        return sorted(set(value))


class ApiKeyResponse(BaseModel):
    id: int
    name: str
    prefix: str
    scopes: list[str]
    org_ids: list[int]
    user_id: int
    username: str | None = None
    created_at: datetime | None
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyResponse):
    # Klartext — erscheint genau einmal, hier. Danach nur noch der Präfix.
    key: str


class ApiKeyOrgInfo(BaseModel):
    id: int
    name: str


class ApiKeyUserInfo(BaseModel):
    id: int
    username: str


class ApiKeyCurrent(BaseModel):
    id: int
    name: str
    prefix: str
    scopes: list[str]
    orgs: list[ApiKeyOrgInfo]
    user: ApiKeyUserInfo
    expires_at: datetime | None
