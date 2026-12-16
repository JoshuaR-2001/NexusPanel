"""Server-Schemas."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

# Harte Grenzen je Server. `ram_limit_mb: 0` hieße in Docker „kein Deckel“,
# negative Werte blieben als Fehler-Zeile stehen und senkten die Org-Summe;
# die Obergrenzen halten Tippfehler (und Kontingent-Spielereien) vom Node fern.
CPU_MIN, CPU_MAX = 1, 64
RAM_MIN_MB, RAM_MAX_MB = 128, 1024 * 1024


class ServerCreate(BaseModel):
    name: str
    template_name: str
    cpu_limit: int = Field(default=1, ge=CPU_MIN, le=CPU_MAX)
    ram_limit_mb: int = Field(default=2048, ge=RAM_MIN_MB, le=RAM_MAX_MB)
    domain: str | None = None
    game_config: dict[str, Any] | None = None
    # Multi-Node: gewünschte Region; ohne Angabe die Standard-Region.
    region_id: int | None = None


class ServerUpdate(BaseModel):
    name: str | None = None
    cpu_limit: int | None = Field(default=None, ge=CPU_MIN, le=CPU_MAX)
    ram_limit_mb: int | None = Field(default=None, ge=RAM_MIN_MB, le=RAM_MAX_MB)
    domain: str | None = None
    game_config: dict[str, Any] | None = None
    field_values: dict[str, Any] | None = None  # Konfigurations-Tab Updates


class ServerResponse(BaseModel):
    id: int
    org_id: int
    name: str
    template_name: str
    container_id: str | None
    status: str
    cpu_limit: int
    ram_limit_mb: int
    port_mappings: str | None
    domain: str | None
    game_config: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ServerAction(BaseModel):
    action: str  # start, stop, restart
