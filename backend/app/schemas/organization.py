"""Organisations-Schemas."""

from datetime import datetime

from pydantic import BaseModel, Field


class OrgCreate(BaseModel):
    name: str
    slug: str
    max_cpu_cores: int = 4
    max_ram_mb: int = 8192
    max_containers: int = 5
    max_backup_gb_per_container: int = 20
    billing_enabled: bool = True
    owner_id: int | None = None  # Optional: anderer User als Owner (nur Super Admin)


class OrgUpdate(BaseModel):
    name: str | None = None
    max_cpu_cores: int | None = None
    max_ram_mb: int | None = None
    max_containers: int | None = None
    max_backup_gb_per_container: int | None = None
    billing_enabled: bool | None = None


class OrgResponse(BaseModel):
    id: int
    name: str
    slug: str
    max_cpu_cores: int
    max_ram_mb: int
    max_containers: int
    max_backup_gb_per_container: int
    billing_enabled: bool
    billing_id: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class OrgMembershipResponse(BaseModel):
    id: int
    user_id: int
    org_id: int
    role: str | None = None  # Legacy role field
    role_id: int | None = None  # New role system
    is_owner: bool = False
    joined_at: datetime
    username: str | None = None
    email: str | None = None

    model_config = {"from_attributes": True}


class OrgMemberAdd(BaseModel):
    # Nur Name oder E-Mail — eine durchgezählte user_id lieferte vorher Name und
    # E-Mail jedes Kontos im Panel (Nutzerliste abgreifbar).
    username: str | None = Field(default=None, min_length=1, max_length=100)
    email: str | None = Field(default=None, min_length=3, max_length=255)
    role: str = "member"  # Legacy: role name for backward compatibility


# Neue Schemas für Custom Roles
class OrgRolePermissionSchema(BaseModel):
    """Einzelne Berechtigung."""

    id: int | None = None
    permission: str

    model_config = {"from_attributes": True}


class OrgRoleCreate(BaseModel):
    """Neue Rolle erstellen."""

    name: str
    description: str | None = None
    color: str | None = None  # Hex-Color #RRGGBB
    permissions: list[str] = []


class OrgRoleUpdate(BaseModel):
    """Rolle aktualisieren."""

    name: str | None = None
    description: str | None = None
    color: str | None = None


class OrgRoleResponse(BaseModel):
    """Rolle mit Berechtigungen."""

    id: int
    org_id: int
    name: str
    description: str | None = None
    is_custom: bool
    color: str | None = None
    created_at: datetime
    permissions: list[OrgRolePermissionSchema] = []
    member_count: int = 0  # Anzahl Mitglieder mit dieser Rolle

    model_config = {"from_attributes": True}


class OrgRoleAssign(BaseModel):
    """Rolle einem Mitglied zuweisen."""

    role_id: int


class RoleTemplateResponse(BaseModel):
    """Vordefinierte Rollen-Vorlage."""

    name: str
    description: str
    permissions: list[str]
    color: str | None = None
