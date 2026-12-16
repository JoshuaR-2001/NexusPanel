"""Pydantic-Schemas für die Discord-Anbindung."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator

# Discord-Snowflake: 17-20 Ziffern. Die harte Prüfung schützt davor, dass
# irgendwo ein Name oder eine Mod-ID als Rollen-ID durchrutscht.
_SNOWFLAKE = re.compile(r"^\d{17,20}$")


class DiscordRoleOut(BaseModel):
    """Eine Rolle aus einem Discord-Server (für die Mapping-Auswahl)."""

    id: str
    name: str
    color: int = 0
    position: int = 0
    managed: bool = False


class RoleMappingIn(BaseModel):
    discord_role_id: str
    discord_role_name: str | None = Field(default=None, max_length=120)
    org_role_id: int

    @field_validator("discord_role_id")
    @classmethod
    def _check_snowflake(cls, v: str) -> str:
        v = v.strip()
        if not _SNOWFLAKE.match(v):
            raise ValueError("Ungültige Discord-Rollen-ID")
        return v


class RoleMappingsIn(BaseModel):
    """Vollständiger Ersatz aller Mappings einer Bindung.

    Absichtlich Vollersatz statt einzelner PATCH-Operationen: die UI zeigt
    ohnehin die komplette Tabelle, und ein Teil-Update hätte bei zwei
    parallelen Editoren einen halben Zustand hinterlassen.
    """

    mappings: list[RoleMappingIn] = Field(default_factory=list, max_length=100)


class RoleMappingOut(BaseModel):
    id: int
    discord_role_id: str
    discord_role_name: str | None = None
    org_role_id: int
    org_role_name: str | None = None
    org_role_color: str | None = None
    org_role_rank: int | None = None


class GuildLinkOut(BaseModel):
    id: int
    guild_id: str
    guild_name: str | None = None
    guild_icon_url: str | None = None
    sync_enabled: bool = True
    last_sync_at: str | None = None
    last_sync_error: str | None = None
    mappings: list[RoleMappingOut] = Field(default_factory=list)


class GuildLinkUpdate(BaseModel):
    sync_enabled: bool


class DiscordStatusOut(BaseModel):
    """Panel-weiter Zustand — was ist überhaupt konfiguriert."""

    login_enabled: bool
    bot_enabled: bool


class DiscordAccountOut(BaseModel):
    """Discord-Verknüpfung des eingeloggten Users (Profil-Seite)."""

    linked: bool
    discord_id: str | None = None
    discord_username: str | None = None
