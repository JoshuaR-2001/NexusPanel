"""Pydantic-Schemas für den python_runner-Template."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.server import CPU_MAX, CPU_MIN, RAM_MAX_MB, RAM_MIN_MB


# ────────── Files ──────────

class RunnerFileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content: str = ""
    enabled: bool = True


class RunnerFileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = None
    enabled: bool | None = None


class RunnerFileResponse(BaseModel):
    id: int
    server_id: int
    name: str
    content: str
    enabled: bool
    updated_at: datetime

    model_config = {"from_attributes": True}


# ────────── Env ──────────

class RunnerEnvItem(BaseModel):
    key: str = Field(min_length=1, max_length=255)
    value: str = ""
    is_secret: bool = False


class RunnerEnvReplace(BaseModel):
    """Voll-Replace aller ENVs eines Servers — einfacher als Einzel-CRUD."""
    items: list[RunnerEnvItem]


class RunnerEnvResponse(BaseModel):
    id: int
    key: str
    value: str  # bei is_secret=True maskiert (••••••), außer reveal=true
    is_secret: bool

    model_config = {"from_attributes": True}


# ────────── Config ──────────

class RunnerConfigUpdate(BaseModel):
    entrypoint: str | None = Field(default=None, min_length=1, max_length=255)
    run_mode: str | None = Field(default=None, pattern="^(daemon|oneshot)$")
    auto_restart: bool | None = None
    webhook_port: int | None = Field(default=None, ge=1, le=65535)
    pip_install: bool | None = None


class RunnerConfigResponse(BaseModel):
    server_id: int
    entrypoint: str
    run_mode: str
    auto_restart: bool
    webhook_port: int
    pip_install: bool
    webhook_subdomain_token: str
    webhook_url: str  # zusammengesetzte volle URL https://<token>.<service>.<base-domain>

    model_config = {"from_attributes": True}


# ────────── Create-Endpoint ──────────

class RunnerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    cpu_limit: int = Field(default=1, ge=CPU_MIN, le=CPU_MAX)
    ram_limit_mb: int = Field(default=512, ge=RAM_MIN_MB, le=RAM_MAX_MB)
    entrypoint: str = "main.py"
    run_mode: str = Field(default="daemon", pattern="^(daemon|oneshot)$")
    auto_restart: bool = True
    webhook_port: int = Field(default=8000, ge=1, le=65535)
    pip_install: bool = True
    region_id: int | None = None


# ────────── Apply ──────────

class ApplyResponse(BaseModel):
    written: int
    removed: int
    errors: list[str]
    restarted: bool
