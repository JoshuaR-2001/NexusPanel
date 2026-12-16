"""Pydantic-Schemas für den Template-Builder (ADR 0002, Phase 2)."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,99}$")
_RESERVED_SLUGS = {
    # Slugs der mitgelieferten YAML-Templates — dürfen von Org-Templates
    # nicht überschrieben werden. System-Admin darf darauf schreiben
    # (eigene Endpoints, andere Validierung).
    "minecraft_java",
    "palworld",
    "factorio",
    "satisfactory",
    "space_engineers",
    "space_engineers_wine",
    "python_runner",
    # Spiele-Welle 1 (2026-07-26). Ohne Eintrag hier könnte eine Org ein
    # eigenes Template mit demselben Slug anlegen und das System-Template
    # überschatten — _collect_visible_templates lässt Org-Templates
    # gewinnen.
    "garrys_mod",
    "cs2",
    "valheim",
    "project_zomboid",
    "minecraft_bedrock",
}


class TemplateTabIn(BaseModel):
    """Tab-Definition wie sie im Builder gepflegt wird."""

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    type: str = Field(min_length=1, max_length=50)
    config: dict[str, Any] | None = None
    enabled: bool = True


class TemplateConfigFieldIn(BaseModel):
    """Wizard-Feld der ``config_fields``-Liste."""

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=160)
    type: Literal["text", "number", "select"] = "text"
    default: str | int | float | None = None
    options: list[str] | None = None
    group: str | None = None


class TemplatePortIn(BaseModel):
    container: int = Field(ge=1, le=65535)
    protocol: Literal["tcp", "udp"] = "tcp"
    description: str | None = None
    # Host-Interface für das Port-Publishing. Ohne Angabe bindet Docker auf
    # 0.0.0.0 (öffentlich). Verwaltungsports wie RCON gehören auf 127.0.0.1 —
    # das Panel erreicht sie über das interne Docker-Netz, nicht über den Host.
    bind: Literal["127.0.0.1"] | None = None
    # Steam-Server (z. B. Space Engineers) melden ihren Port selbst bei Steam an.
    # Bekommt ein zweiter Server einen anderen Host-Port, muss er im Container auf
    # genau dieser Nummer lauschen — sonst meldet er die Adresse des ersten Servers.
    # Mit dieser Angabe folgt der Container-Port dem Host-Port, und die Nummer
    # steht dem Startscript in der genannten Umgebungsvariable zur Verfügung.
    match_host_env: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{1,63}$")


class TemplateVolumeIn(BaseModel):
    container: str = Field(min_length=1, max_length=300)
    description: str | None = None


class TemplateRconHttpIn(BaseModel):
    """HTTP-Befehlskanal — für Server mit eigener Admin-API.

    Platzhalter in ``path``, ``headers`` und ``body``:
    ``{command}`` (wörtlich), ``{command_json}`` (für JSON-Bodies
    escaped), ``{command_url}`` (URL-kodiert) und ``{password}``.
    """

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    scheme: Literal["http", "https"] = "http"
    path: str = Field(min_length=1, max_length=500)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = Field(default=None, max_length=4000)
    # Punkt-Pfad in eine JSON-Antwort, z. B. "result.output". Ohne
    # Angabe wird die Rohantwort angezeigt.
    response_path: str | None = Field(default=None, max_length=200)
    timeout: float = Field(default=10.0, ge=1.0, le=30.0)

    @field_validator("headers")
    @classmethod
    def _limit_headers(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > 20:
            raise ValueError("Höchstens 20 Header erlaubt")
        for key, value in v.items():
            if not re.match(r"^[A-Za-z0-9-]{1,100}$", key):
                raise ValueError(f"Ungültiger Header-Name: {key}")
            if len(value) > 1000:
                raise ValueError(f"Header '{key}' ist zu lang")
        return v

    @field_validator("path")
    @classmethod
    def _validate_path(cls, v: str) -> str:
        """K1 (SSRF): Der Pfad muss ein absoluter Pfad sein und darf keine
        Authority einleiten. Verhindert, dass ein Template die HTTP-RCON-Anfrage
        vom Server-Container auf einen fremden internen Host (z.B. den
        Docker-Socket-Proxy) umlenkt. Zur Laufzeit prüft der Adapter zusätzlich
        den aufgelösten Host, weil `{command}` erst dort eingesetzt wird.
        """
        if not v.startswith("/") or v.startswith("//"):
            raise ValueError("path muss ein absoluter Pfad sein (mit '/', nicht '//')")
        if "@" in v.split("{command", 1)[0]:
            raise ValueError("path darf keine Authority ('@') enthalten")
        return v


class TemplateRconStdinIn(BaseModel):
    """Befehle in die Standardeingabe des Containers schreiben.

    Für Server ohne jede Fernsteuerung. Setzt voraus, dass der
    Spielprozess seine Konsole von stdin liest. Der Container wird für
    dieses Protokoll mit offener stdin erzeugt — bestehende Server
    brauchen dafür ein **Recreate**.
    """

    # Antwort aus den neu hinzugekommenen Logzeilen lesen.
    read_logs: bool = True
    wait_seconds: float = Field(default=1.0, ge=0.1, le=10.0)
    tail: int = Field(default=40, ge=1, le=500)


class TemplateRconIn(BaseModel):
    """Befehlskanal eines Templates ("RCON" im weiteren Sinn).

    Ohne Befehlskanal gibt es im Panel keine Konsole (die Shell-Console
    wurde aus Sicherheitsgründen entfernt, siehe K2) und keine
    RCON-basierte Spielerliste.

    ``protocol`` wählt das Verfahren:

    * ``source`` — binäres Source-RCON (Minecraft, Factorio, Palworld, ARK)
    * ``http``   — beliebige HTTP-Admin-API, siehe ``http``
    * ``stdin``  — Eingabe direkt in den Spielprozess, siehe ``stdin``

    ``password_env`` referenziert die ENV-Variable, in der das Passwort
    liegt — das Passwort selbst steht nie im Template.
    """

    protocol: Literal["source", "http", "stdin"] = "source"
    # Bei 'stdin' wird kein Port gebraucht; Default hält alte Templates
    # (die nur port/password_env kennen) unverändert gültig.
    port: int = Field(default=25575, ge=1, le=65535)
    password_env: str = Field(
        default="RCON_PASSWORD",
        min_length=1,
        max_length=64,
        pattern=r"^[A-Z][A-Z0-9_]*$",
    )
    list_command: str | None = Field(default=None, max_length=120)
    list_format: str | None = Field(default=None, max_length=60)
    # Befehl, der den Server sauber beendet (z. B. "quit"). Das Panel schickt ihn
    # vor jedem Stopp/Neustart/Neu-Erstellen und wartet auf das Ende des Containers.
    stop_command: str | None = Field(default=None, max_length=100)
    parse_regex: str | None = Field(default=None, max_length=300)
    http: TemplateRconHttpIn | None = None
    stdin: TemplateRconStdinIn | None = None

    @field_validator("parse_regex")
    @classmethod
    def _validate_regex(cls, v: str | None) -> str | None:
        """Kaputte Regex sollen beim Speichern auffallen, nicht erst live."""
        if v:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"Ungültiger regulärer Ausdruck: {exc}") from exc
            from app.services.log_parser import is_catastrophic_pattern

            if is_catastrophic_pattern(v):
                raise ValueError(
                    "Regulärer Ausdruck mit verschachtelten Quantoren (z. B. `(a+)+`) ist nicht erlaubt — "
                    "er würde das Panel bei passenden Eingaben lahmlegen"
                )
        return v

    @model_validator(mode="after")
    def _require_protocol_config(self) -> "TemplateRconIn":
        if self.protocol == "http" and self.http is None:
            raise ValueError("protocol 'http' braucht einen 'http'-Block mit 'path'")
        return self


class TemplateBase(BaseModel):
    """Gemeinsame Basisfelder für Create/Update.

    ``volumes`` ist absichtlich kein Feld auf der Org-Variante: Org-User
    dürfen Volumes nicht setzen — das Backend leitet sie aus
    ``files_root`` ab (siehe ``api/templates._auto_volumes``). Pydantic
    ignoriert ein eingehendes ``volumes`` damit silent (extra=allow ist
    Default-False), und selbst wenn es ankäme, würde der API-Layer es
    verwerfen.
    """

    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    category: str | None = Field(default=None, max_length=50)
    icon: str | None = Field(default=None, max_length=120)
    image: str = Field(min_length=1, max_length=300)
    # 'udp' war hier bis 2026-07-25 nicht gelistet, obwohl generate_labels
    # und build_container_config es seit jeher unterstützen und vier der
    # mitgelieferten Templates (Palworld, Factorio, Satisfactory, Space
    # Engineers) es nutzen. Folge: im Builder liess sich kein UDP-Spiel
    # anlegen, und ein Export/Import dieser Templates scheiterte.
    routing: Literal["tcp", "udp", "http"] = "tcp"
    default_port: int | None = Field(default=None, ge=1, le=65535)
    ports: list[TemplatePortIn] = Field(default_factory=list)
    environment: dict[str, str] = Field(default_factory=dict)
    config_fields: list[TemplateConfigFieldIn] = Field(default_factory=list)
    files_root: str | None = Field(default=None, max_length=300)
    command_template: str | None = None
    # Bundle-Pfad des Startscripts. Wird beim Import zu command_template
    # aufgelöst und hier nur als Herkunftsangabe behalten, damit ein
    # Export das Bundle originalgetreu zurückgibt.
    command_file: str | None = Field(default=None, max_length=255)
    run_mode: Literal["daemon", "oneshot", "attach"] | None = None
    tabs: list[TemplateTabIn] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
    rcon: TemplateRconIn | None = None
    visibility: Literal["private", "public"] = "private"
    beta: bool = False


class TemplateCreate(TemplateBase):
    slug: str = Field(min_length=3, max_length=100)

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, v: str) -> str:
        v = v.strip().lower()
        if not _SLUG_RE.match(v):
            raise ValueError(
                "Slug nur aus a-z, 0-9, _ und - (Länge 3–100, kein führender Strich)"
            )
        if v in _RESERVED_SLUGS:
            raise ValueError(f"Slug '{v}' ist für System-Templates reserviert")
        return v


class TemplateUpdate(BaseModel):
    """Vollständiges Update — alle Felder optional, Slug nicht änderbar.

    Ungenannte Felder bleiben unverändert. Wer ein Feld auf den Default
    zurücksetzen will, sendet es explizit mit dem leeren Wert.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    category: str | None = Field(default=None, max_length=50)
    icon: str | None = Field(default=None, max_length=120)
    image: str | None = Field(default=None, min_length=1, max_length=300)
    routing: Literal["tcp", "udp", "http"] | None = None
    default_port: int | None = Field(default=None, ge=1, le=65535)
    ports: list[TemplatePortIn] | None = None
    environment: dict[str, str] | None = None
    config_fields: list[TemplateConfigFieldIn] | None = None
    files_root: str | None = None
    command_template: str | None = None
    command_file: str | None = Field(default=None, max_length=255)
    run_mode: Literal["daemon", "oneshot", "attach"] | None = None
    tabs: list[TemplateTabIn] | None = None
    actions: list[dict[str, Any]] | None = None
    rcon: TemplateRconIn | None = None
    visibility: Literal["private", "public"] | None = None
    beta: bool | None = None


class TemplateAdminCreate(TemplateBase):
    """Super-Admin-Variante: visibility kann auch ``system`` sein.

    Admin darf zusätzlich ``volumes`` direkt pflegen — System-Templates
    wie Minecraft brauchen mehrere Mounts (z. B. /data und /mods), und
    dem Super-Admin wird hier vertraut.
    """

    slug: str = Field(min_length=3, max_length=100)
    visibility: Literal["system", "public"] = "system"
    volumes: list[TemplateVolumeIn] = Field(default_factory=list)

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, v: str) -> str:
        v = v.strip().lower()
        if not _SLUG_RE.match(v):
            raise ValueError(
                "Slug nur aus a-z, 0-9, _ und - (Länge 3–100, kein führender Strich)"
            )
        return v


class TemplateAdminUpdate(TemplateUpdate):
    visibility: Literal["system", "public"] | None = None  # type: ignore[assignment]
    volumes: list[TemplateVolumeIn] | None = None


class TemplateImportRequest(BaseModel):
    """Body für den YAML-Import: der rohe Dateiinhalt als String.

    256 KiB reichen für jedes realistische Template und begrenzen
    gleichzeitig Parser-Ressourcen (YAML-Bomben, riesige Uploads).
    """

    yaml: str = Field(min_length=1, max_length=262_144)


class TemplateCloneRequest(BaseModel):
    """Body für Marketplace-Klon: optional neue Identität in der Ziel-Org."""

    new_slug: str | None = Field(default=None, min_length=3, max_length=100)
    new_name: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("new_slug")
    @classmethod
    def _validate_slug(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if not _SLUG_RE.match(v):
            raise ValueError(
                "Slug nur aus a-z, 0-9, _ und - (Länge 3–100, kein führender Strich)"
            )
        if v in _RESERVED_SLUGS:
            raise ValueError(f"Slug '{v}' ist reserviert")
        return v
