"""Template-Endpoints: Service-Templates lesen + im Builder pflegen.

Phase 1 (ADR 0002): DB ist Source-of-Truth für alle Templates,
YAML-Dateien werden beim Backend-Start in die DB geseedet
(``services/template_seed.py``), bleiben aber als Fallback liegen.
Phase 2 ergänzt CRUD-Endpoints für Org- und System-Templates plus
einen Marketplace-Klon-Endpoint.
"""

import posixpath
import re
from datetime import datetime
from typing import Any

import yaml
from fastapi import APIRouter, Depends, File, Path, Query, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_org_membership
from app.core.errors import AppError, NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole, require
from app.models.base import get_db
from app.models.org_template import OrgTemplate
from app.models.organization import OrgMembership
from app.models.template_file import TemplateFile
from app.models.user import User
from app.schemas.template import (
    _RESERVED_SLUGS,
    TemplateAdminCreate,
    TemplateAdminUpdate,
    TemplateCloneRequest,
    TemplateCreate,
    TemplateImportRequest,
    TemplateUpdate,
)
from app.services.template_bundle import (
    MAX_ZIP_BYTES,
    BundleError,
    read_zip,
    resolve_command,
    write_zip,
)
from app.services.api_keys import api_key_access
from app.services.template_seed import _SLUG_TABS, _default_tabs
from app.services.templates import get_template, list_templates, reload_templates


# Vollständige Liste der Systemverzeichnisse nach FHS. Ein vom Panel
# verwaltetes (und damit leeres) Volume über einem dieser Pfade macht den
# Container unbrauchbar — /etc ohne passwd, /usr ohne Binaries. Die Liste
# ist abgeschlossen: der FHS definiert genau diese Wurzelverzeichnisse,
# es kommen keine neuen dazu.
#
# Bewusst NICHT gesperrt: /home, /opt, /srv, /media, /mnt und alles
# darunter — genau dort liegen Spieldaten (z. B. /home/container bei
# Pterodactyl-artigen Images).
_SYSTEM_ROOTS = frozenset({
    "bin", "boot", "dev", "etc", "lib", "lib32", "lib64", "libx32",
    "proc", "root", "run", "sbin", "sys", "usr", "var",
})

# Zulässige Form eines Container-Pfads: absolut, keine Sonderzeichen,
# kein Leerraum. Das schließt Shell-Metazeichen und Steuerzeichen aus,
# bevor der Pfad überhaupt in eine Docker-Mount-Spezifikation wandert.
_CONTAINER_PATH_RE = re.compile(r"^/[A-Za-z0-9][A-Za-z0-9._/-]*$")

_DEFAULT_FILES_ROOT = "/data"


def _normalize_container_path(raw: str | None) -> str | None:
    """Container-Pfad normalisieren und prüfen.

    Gibt den bereinigten Pfad zurück oder ``None``, wenn er nicht
    zulässig ist. Normalisiert wird **vor** der Prüfung, damit Varianten
    wie ``/data/../etc`` oder ``//etc//`` nicht an ihr vorbeikommen.
    """
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate.startswith("/"):
        return None
    # Kollabiert //, löst . und .. auf, entfernt abschließende Slashes.
    candidate = posixpath.normpath(candidate)
    if candidate in ("/", ".", ""):
        return None
    if not _CONTAINER_PATH_RE.match(candidate):
        return None
    if len(candidate) > 300:
        return None
    first_segment = candidate.split("/", 2)[1]
    if first_segment in _SYSTEM_ROOTS:
        return None
    return candidate


def _auto_volumes(files_root: str | None) -> list[dict[str, str]]:
    """Leitet die Volume-Liste server-seitig ab.

    Org-Templates dürfen keine Host-Pfade oder beliebige Container-Pfade
    setzen — die Mount-Source ist immer ein vom Backend verwalteter
    named-Docker-Volume, der Container-Pfad ist entweder ein geprüftes
    ``files_root`` oder der harte Default ``/data``.

    Die Prüfung normalisiert zuerst (``/data/../etc`` wird zu ``/etc``)
    und lehnt danach Systemverzeichnisse ab. Vorher war es ein
    Präfix-Vergleich auf der Rohzeichenkette — der ließ unter anderem
    ``/run`` und Pfade mit ``..`` durch.
    """
    target = _normalize_container_path(files_root) or _DEFAULT_FILES_ROOT
    return [{"container": target, "description": "Persistente Daten (vom Panel verwaltet)"}]


def _payload_to_orm_kwargs(
    payload: TemplateCreate | TemplateAdminCreate,
    *,
    auto_volumes: bool,
) -> dict[str, Any]:
    """Mapped Pydantic-Payload auf ORM-Spalten.

    ``auto_volumes=True`` (Org-CRUD) verwirft die User-Volumes und ersetzt
    sie durch ``_auto_volumes(files_root)``. Admin-CRUD darf weiterhin
    Volumes pflegen (System-Templates wie Minecraft brauchen mehrere).
    """
    data = payload.model_dump(mode="json")
    volumes = _auto_volumes(data.get("files_root")) if auto_volumes else (data.get("volumes") or [])
    return {
        "slug": data["slug"],
        "name": data["name"],
        "description": data.get("description") or "",
        "category": data.get("category"),
        "icon": data.get("icon"),
        "image": data["image"],
        "image_source": "registry",
        "routing": data.get("routing", "tcp"),
        "default_port": data.get("default_port"),
        "ports": data.get("ports") or [],
        "environment": data.get("environment") or {},
        "config_fields": data.get("config_fields") or [],
        "volumes": volumes,
        "files_root": data.get("files_root"),
        "command_template": data.get("command_template"),
        "command_file": data.get("command_file"),
        "run_mode": data.get("run_mode"),
        "tabs": data.get("tabs") or [],
        "actions": data.get("actions") or [],
        "rcon": data.get("rcon"),
        "visibility": data.get("visibility", "private"),
        "beta": bool(data.get("beta", False)),
    }


def _apply_update(
    ot: OrgTemplate,
    payload: TemplateUpdate | TemplateAdminUpdate,
    *,
    auto_volumes: bool,
) -> None:
    """Vermeidet Boilerplate: nur explizit gesetzte Felder werden überschrieben.

    Bei ``auto_volumes=True`` (Org-PUT) wird ``volumes`` aus dem Payload
    ignoriert und stattdessen jedes Mal aus ``files_root`` neu abgeleitet —
    so kann auch ein direkter PUT mit volumes-Liste keinen Pfad setzen.
    """
    fields = payload.model_dump(mode="json", exclude_unset=True)
    if auto_volumes:
        fields.pop("volumes", None)
    for key, value in fields.items():
        setattr(ot, key, value)
    if auto_volumes:
        ot.volumes = _auto_volumes(ot.files_root)
    ot.version = (ot.version or 1) + 1
    ot.updated_at = datetime.utcnow()


def _serialize_db_template(ot: OrgTemplate, scope: str) -> dict[str, Any]:
    """Vollständige Template-Antwort aus dem DB-Modell."""
    return {
        "id": ot.id,
        "slug": ot.slug,
        "name": ot.name,
        "description": ot.description or "",
        "category": ot.category,
        "icon": ot.icon,
        "visibility": ot.visibility or "private",
        "beta": bool(ot.beta),
        "image": ot.image,
        "image_source": ot.image_source or "registry",
        "routing": ot.routing or "tcp",
        "default_port": ot.default_port,
        "ports": ot.ports or [],
        "environment": ot.environment or {},
        "config_fields": ot.config_fields or [],
        "volumes": ot.volumes or [],
        "files_root": ot.files_root,
        "command_template": ot.command_template,
        "command_file": ot.command_file,
        "run_mode": ot.run_mode,
        "tabs": ot.tabs or [],
        "actions": ot.actions or [],
        "rcon": ot.rcon or {},
        "player_list": ot.player_list_config or {},
        "console": ot.console_config or {},
        "mods": {"enabled": bool(ot.mods_enabled), **(ot.mods_config or {})},
        "mods_enabled": bool(ot.mods_enabled),
        "version": ot.version or 1,
        "scope": scope,
        "org_id": ot.org_id,
    }


def _serialize_yaml_fallback(yaml_data: dict[str, Any]) -> dict[str, Any]:
    """YAML-Fallback, wenn der DB-Seed (noch) nicht durchgelaufen ist.

    Leitet ``tabs`` analog zum Seed ab, sodass das Frontend in beiden
    Fällen denselben Datenshape sieht.
    """
    slug = yaml_data["slug"]
    tabs = _SLUG_TABS.get(slug) or _default_tabs(yaml_data)
    files_cfg = yaml_data.get("files") or {}
    mods_cfg = yaml_data.get("mods") or {}
    return {
        "id": None,
        "slug": slug,
        "name": yaml_data["name"],
        "description": yaml_data.get("description", ""),
        "category": yaml_data.get("category"),
        "icon": None,
        "visibility": "system",
        "beta": bool(yaml_data.get("beta", False)),
        "image": yaml_data["image"],
        "image_source": "registry",
        "routing": yaml_data.get("routing", "tcp"),
        "default_port": yaml_data.get("default_port"),
        "ports": yaml_data.get("ports") or [],
        "environment": yaml_data.get("environment") or {},
        "config_fields": yaml_data.get("config_fields") or [],
        "volumes": yaml_data.get("volumes") or [],
        "files_root": files_cfg.get("root"),
        "command_template": yaml_data.get("command_template"),
        "command_file": yaml_data.get("command_file"),
        "run_mode": None,
        "tabs": tabs,
        "actions": [],
        "rcon": yaml_data.get("rcon") or {},
        "player_list": yaml_data.get("player_list") or {},
        "console": yaml_data.get("console") or {},
        "mods": mods_cfg,
        "mods_enabled": bool(mods_cfg.get("enabled", False)),
        "version": 1,
        "scope": "global",
        "org_id": None,
    }


# Felder der Kartenansichten (Server erstellen, Builder). Alles Weitere
# (Umgebung, Startbefehl, Felder, Tabs …) holt der Aufrufer über den
# Einzelabruf — die volle Liste war rund 20-mal so groß.
_CARD_FIELDS = (
    "id", "slug", "name", "description", "category", "icon", "visibility",
    "beta", "image", "routing", "version", "scope", "org_id",
)


def _card(full: dict[str, Any]) -> dict[str, Any]:
    """Schlanke Listen-Antwort aus der vollen Serialisierung."""
    card = {key: full[key] for key in _CARD_FIELDS}
    card["tab_count"] = len(full["tabs"])
    return card


async def _collect_visible_templates(
    db: AsyncSession, org_id: int | None
) -> list[dict[str, Any]]:
    """Alle für eine Org sichtbaren Templates sammeln.

    Reihenfolge: System → Org-spezifisch → Marketplace (public).
    System-Slugs aus YAML werden nur ergänzt, wenn die DB sie (noch)
    nicht enthält — schützt gegen unvollständigen Seed.
    """
    out: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    # 1) System-Templates (org_id IS NULL, visibility=system)
    sys_rows = (
        await db.execute(
            select(OrgTemplate)
            .where(OrgTemplate.org_id.is_(None))
            .order_by(OrgTemplate.name)
        )
    ).scalars().all()
    for ot in sys_rows:
        out.append(_serialize_db_template(ot, scope="global"))
        seen_slugs.add(ot.slug)

    # 2) Org-Templates (private + public)
    if org_id is not None:
        org_rows = (
            await db.execute(
                select(OrgTemplate)
                .where(OrgTemplate.org_id == org_id)
                .order_by(OrgTemplate.name)
            )
        ).scalars().all()
        for ot in org_rows:
            out.append(_serialize_db_template(ot, scope="org"))
            seen_slugs.add(ot.slug)

        # 3) Marketplace: public-Templates anderer Orgs
        marketplace = (
            await db.execute(
                select(OrgTemplate)
                .where(
                    OrgTemplate.org_id.is_not(None),
                    OrgTemplate.org_id != org_id,
                    OrgTemplate.visibility == "public",
                )
                .order_by(OrgTemplate.name)
            )
        ).scalars().all()
        for ot in marketplace:
            out.append(_serialize_db_template(ot, scope="marketplace"))

    # 4) YAML-Fallback nur für Slugs, die nicht aus der DB kamen
    for yaml_data in list_templates():
        slug = yaml_data.get("slug")
        if not slug or slug in seen_slugs:
            continue
        full_yaml = get_template(slug)
        if full_yaml is None:
            continue
        out.append(_serialize_yaml_fallback(full_yaml))

    return out


# Haupt-Router für globale Template-Liste (in main.py mit /api prefix einhaengen — siehe Original)
global_router = APIRouter(prefix="/api/templates", tags=["Templates"])


@global_router.get("", response_model=list[dict[str, Any]])
@api_key_access("lesen", org="query")
async def get_templates(
    user: User = Depends(get_current_user),
    org_id: int | None = Query(None, description="Org-ID um auch Org-Templates zu laden"),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Alle für den User sichtbaren Templates auflisten.

    M1 (IDOR): `_collect_visible_templates` liefert für eine `org_id` auch deren
    **private** Templates (inkl. `environment`, `image`, `command_template`).
    Deshalb muss der Aufrufer Mitglied dieser Org sein (oder Super-Admin) —
    sonst ließen sich über einen geratenen `org_id`-Query fremde Org-Templates
    abziehen. Ohne `org_id` werden nur System-Templates zurückgegeben.
    """
    if org_id is not None:
        # Wie die Org-Route: `template.view` (schneidet bei API-Schlüsseln mit den
        # Scopes) statt bloßer Mitgliedschaft — die Liste enthält private Templates
        # samt environment und command_template.
        from app.core.permissions import check_permission_async

        await check_permission_async(db, user, org_id, "template.view")
    templates = await _collect_visible_templates(db, org_id)
    # API-Schlüssel haben keinen Einzelabruf — für sie bleibt die Liste
    # vollständig (Vertrag aus docs/API_KEYS.md).
    if getattr(user, "api_key_context", None) is not None:
        return templates
    return [_card(t) for t in templates]


@global_router.get("/{slug}")
async def get_template_detail(
    slug: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Template-Details nach Slug abrufen.

    Sucht in dieser Reihenfolge: System (org_id IS NULL) → Org-Template, das
    der Aufrufer sehen darf → YAML-Fallback. Liefert IMMER tabs +
    Vollkonfiguration.

    S4 (2026-07-25): Der Org-Zweig hatte **keinen** Org-Filter
    (`select(...).where(slug == slug).limit(1)`). Damit konnte jeder
    eingeloggte Nutzer das Template einer beliebigen fremden Organisation
    abrufen — samt `environment`, `rcon` (Default-Passwörter),
    `command_template` und `image`. Slugs sind ratbar, und seit die
    Registrierung offensteht (S5) ist „eingeloggt" keine nennenswerte
    Hürde. Jetzt gilt dieselbe Sichtbarkeitsregel wie in
    `_resolve_visible_template`: eigene Orgs oder `visibility='public'`.
    """
    sys_row = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.slug == slug, OrgTemplate.org_id.is_(None)
            )
        )
    ).scalar_one_or_none()
    if sys_row is not None:
        return _serialize_db_template(sys_row, scope="global")

    org_query = select(OrgTemplate).where(OrgTemplate.slug == slug)
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        own_org_ids = (
            await db.execute(
                select(OrgMembership.org_id).where(OrgMembership.user_id == user.id)
            )
        ).scalars().all()
        visible = [OrgTemplate.visibility == "public"]
        if own_org_ids:
            visible.append(OrgTemplate.org_id.in_(own_org_ids))
        org_query = org_query.where(or_(*visible))
    org_row = (await db.execute(org_query.limit(1))).scalar_one_or_none()
    if org_row is not None:
        return _serialize_db_template(org_row, scope="org")

    yaml_data = get_template(slug)
    if yaml_data is not None:
        return _serialize_yaml_fallback(yaml_data)

    raise NotFoundError("Template", slug)


# Router für org-spezifische Templates (wird mit /api prefix eingebunden)
org_templates_router = APIRouter(prefix="/orgs/{org_id}", tags=["Org-Templates"])


@org_templates_router.get("/templates", response_model=list[dict[str, Any]])
async def list_org_templates(
    org_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    _: Any = Depends(require("template.view")),  # S8
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Alle für eine Org sichtbaren Templates (System + Org + Marketplace), schlank."""
    return [_card(t) for t in await _collect_visible_templates(db, org_id)]


@org_templates_router.get("/templates/{template_id}")
async def get_org_template(
    org_id: int,
    template_id: int = Path(..., description="ID des Org-Templates"),
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    _: Any = Depends(require("template.view")),  # S8
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Org-Template nach ID abrufen (volle Datenstruktur)."""
    ot = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.id == template_id, OrgTemplate.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Org-Template", template_id)

    return _serialize_db_template(ot, scope="org")


# ────── Org-CRUD (Builder, Phase 2) ──────


@org_templates_router.post("/templates", status_code=201)
async def create_org_template(
    payload: TemplateCreate,
    org_id: int,
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Neues Org-Template anlegen.

    Slug muss innerhalb der Org einzigartig sein und darf nicht mit einem
    System-Template-Slug kollidieren — die ``visibility=private``- bzw.
    ``public``-Templates leben unter (org_id, slug), System unter
    (NULL, slug). Wir lassen den ``slug``-Validator des Schemas die
    reservierten Slugs filtern.
    """
    # Doppel-Slug innerhalb der Org verhindern
    duplicate = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.org_id == org_id, OrgTemplate.slug == payload.slug
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise AppError("CONFLICT", f"Slug '{payload.slug}' existiert bereits in dieser Org", 409)

    kwargs = _payload_to_orm_kwargs(payload, auto_volumes=True)
    ot = OrgTemplate(
        org_id=org_id,
        created_by=user.id,
        version=1,
        **kwargs,
    )
    db.add(ot)
    await db.commit()
    await db.refresh(ot)
    return _serialize_db_template(ot, scope="org")


@org_templates_router.put("/templates/{template_id}")
async def update_org_template(
    payload: TemplateUpdate,
    org_id: int,
    template_id: int,
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bestehendes Org-Template bearbeiten. ``version += 1``."""
    ot = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.id == template_id, OrgTemplate.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Org-Template", template_id)

    _apply_update(ot, payload, auto_volumes=True)
    await db.commit()
    await db.refresh(ot)
    return _serialize_db_template(ot, scope="org")


@org_templates_router.delete("/templates/{template_id}", status_code=204)
async def delete_org_template(
    org_id: int,
    template_id: int,
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Org-Template löschen.

    Bricht ab, falls noch Server dieses Slug nutzen — Datenintegrität.
    """
    ot = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.id == template_id, OrgTemplate.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Org-Template", template_id)

    # Server-Referenz prüfen — Lokal-Import wegen zirkulärer Abhängigkeit.
    from app.models.server import Server

    server_count = (
        await db.execute(
            select(Server).where(Server.org_id == org_id, Server.template_name == ot.slug).limit(1)
        )
    ).first()
    if server_count is not None:
        raise AppError(
            "CONFLICT",
            "Template wird noch von Servern verwendet. Bitte zuerst die Server löschen oder migrieren.",
            409,
        )

    await db.delete(ot)
    await db.commit()


@org_templates_router.post("/templates/clone/{source_template_id}", status_code=201)
async def clone_marketplace_template(
    source_template_id: int,
    payload: TemplateCloneRequest,
    org_id: int,
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Public/System-Template in die eigene Org klonen.

    Quellen sind erlaubt: ``visibility='public'`` (Marketplace) oder
    ``visibility='system'``. Das Klon wird als ``private`` in der
    Ziel-Org angelegt — der Klon ist editierbar, das Original nicht.
    """
    src = (
        await db.execute(select(OrgTemplate).where(OrgTemplate.id == source_template_id))
    ).scalar_one_or_none()
    if src is None:
        raise NotFoundError("Template", source_template_id)
    if src.visibility not in {"public", "system"}:
        raise AppError("FORBIDDEN", "Dieses Template kann nicht geklont werden", 403)
    if src.org_id == org_id:
        raise AppError(
            "CONFLICT",
            "Template gehört bereits dieser Org — kein Klon nötig",
            409,
        )

    # Der Klon eines System-Templates darf dessen reservierten Slug nicht
    # behalten — er würde das System-Template für die ganze Org verdecken
    # (DB-first: Org vor System). Also immer ein eigener Slug (`-copy`, frei).
    new_slug = await _free_slug(db, org_id, payload.new_slug or src.slug, reserved_suffix="-copy")
    new_name = payload.new_name or src.name

    # Volumes beim Marketplace-Klon (visibility='public') vom Backend ableiten —
    # die Quelle stammt von einer fremden Org und ist nicht vertrauenswürdig.
    # System-Templates (visibility='system') werden vom Super-Admin gepflegt und
    # behalten ihre Original-Volumes (z. B. Minecraft mit /data + /mods).
    cloned_volumes = src.volumes if src.visibility == "system" else _auto_volumes(src.files_root)

    clone = OrgTemplate(
        org_id=org_id,
        slug=new_slug,
        name=new_name,
        description=src.description,
        category=src.category,
        icon=src.icon,
        visibility="private",
        beta=src.beta,
        image=src.image,
        image_source=src.image_source,
        routing=src.routing,
        default_port=src.default_port,
        ports=src.ports,
        environment=src.environment,
        config_fields=src.config_fields,
        volumes=cloned_volumes,
        files_root=src.files_root,
        command_template=src.command_template,
        run_mode=src.run_mode,
        tabs=src.tabs,
        actions=src.actions,
        rcon=src.rcon,
        player_list_config=src.player_list_config,
        console_config=src.console_config,
        mods_enabled=src.mods_enabled,
        mods_config=src.mods_config,
        version=1,
        created_by=user.id,
    )
    db.add(clone)
    await db.commit()
    await db.refresh(clone)
    return _serialize_db_template(clone, scope="org")


# ────── Export / Import (YAML + ZIP-Bundle) ──────

# Felder, die eine Export-Datei enthält. Bewusst KEINE volumes (werden
# beim Import serverseitig abgeleitet), KEINE visibility (Import ist
# immer private) und KEINE Org-/User-IDs.
_EXPORT_FIELDS = (
    "slug",
    "name",
    "description",
    "category",
    "icon",
    "image",
    "routing",
    "default_port",
    "ports",
    "environment",
    "config_fields",
    "files_root",
    "command_template",
    "command_file",
    "run_mode",
    "tabs",
    "rcon",
    "beta",
)

_EXPORT_FORMAT_VERSION = 1


async def _load_template_files(db: AsyncSession, template_id: int) -> dict[str, str]:
    """Bundle-Dateien eines Templates als ``{pfad: inhalt}``."""
    rows = (
        await db.execute(
            select(TemplateFile)
            .where(TemplateFile.template_id == template_id)
            .order_by(TemplateFile.path)
        )
    ).scalars().all()
    return {row.path: row.content for row in rows}


async def _replace_template_files(
    db: AsyncSession, template_id: int, files: dict[str, str]
) -> None:
    """Bundle-Dateien eines Templates vollständig ersetzen."""
    for row in (
        await db.execute(
            select(TemplateFile).where(TemplateFile.template_id == template_id)
        )
    ).scalars().all():
        await db.delete(row)
    await db.flush()
    for path, content in files.items():
        db.add(TemplateFile(template_id=template_id, path=path, content=content))


def _build_manifest(ot: OrgTemplate, *, bundled: bool) -> str:
    """Manifest-YAML für den Export erzeugen.

    ``bundled=True`` (ZIP): liegt das Startscript als Datei im Bundle,
    wird ``command_template`` weggelassen — ``command_file`` ist die
    Quelle, alles andere wäre eine zweite Wahrheit im selben Archiv.
    ``bundled=False`` (Einzel-YAML): umgekehrt, die YAML muss für sich
    allein funktionieren und trägt das aufgelöste Script.
    """
    data = _serialize_db_template(ot, scope="export")
    payload: dict[str, Any] = {"nexus_template": _EXPORT_FORMAT_VERSION}
    skip = {"command_template"} if (bundled and ot.command_file) else {"command_file"}
    for field in _EXPORT_FIELDS:
        if field in skip:
            continue
        value = data.get(field)
        if value not in (None, [], {}, ""):
            payload[field] = value
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)


async def _resolve_visible_template(
    db: AsyncSession, org_id: int, template_id: int
) -> OrgTemplate:
    """Template laden und prüfen, dass die Org es sehen darf."""
    ot = (
        await db.execute(select(OrgTemplate).where(OrgTemplate.id == template_id))
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Template", template_id)
    visible = ot.org_id == org_id or ot.org_id is None or ot.visibility == "public"
    if not visible:
        raise AppError("FORBIDDEN", "Kein Zugriff auf dieses Template", 403)
    return ot


async def _free_slug(db: AsyncSession, org_id: int, wanted: str, *, reserved_suffix: str = "-import") -> str:
    """Freien Slug in der Ziel-Org finden (Kollision → ``-copy``-Suffix).

    Reservierte System-Slugs bekommen `reserved_suffix` — sie würden sonst
    das System-Template dieser Org verdecken.
    """
    slug = (wanted or "").strip().lower()
    if slug in _RESERVED_SLUGS:
        slug = f"{slug}{reserved_suffix}"
    base_slug = slug or "import"
    candidate = base_slug
    for i in range(2, 20):
        exists = (
            await db.execute(
                select(OrgTemplate).where(
                    OrgTemplate.org_id == org_id, OrgTemplate.slug == candidate
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            break
        candidate = f"{base_slug}-copy{'' if i == 2 else i}"
    return candidate


@org_templates_router.get("/templates/{template_id}/export")
async def export_org_template(
    org_id: int,
    template_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    _: Any = Depends(require("template.view")),  # S8
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Template als einzelne YAML-Datei herunterladen (Kurzform).

    Erlaubt für alles, was die Org ohnehin sehen darf: eigene Templates,
    System-Templates und Marketplace-Templates (public).

    Die YAML ist die *flache* Form: das Startscript steht aufgelöst in
    ``command_template``, Bundle-Dateien (Doku, Seed-Dateien) sind nicht
    enthalten. Wer das vollständige Bundle will, nimmt ``/export.zip``.
    """
    ot = await _resolve_visible_template(db, org_id, template_id)
    return Response(
        content=_build_manifest(ot, bundled=False),
        media_type="application/x-yaml; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{ot.slug}.nexus-template.yaml"'
        },
    )


@org_templates_router.get("/templates/{template_id}/export.zip")
async def export_org_template_bundle(
    org_id: int,
    template_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    _: Any = Depends(require("template.view")),  # S8
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Template als vollständiges Bundle-ZIP herunterladen.

    Enthält ``template.yaml`` plus alle Bundle-Dateien (``scripts/``,
    ``files/``, ``docs/``). Das Ergebnis lässt sich unverändert wieder
    importieren — und dazwischen mit einem normalen Editor bearbeiten.
    """
    ot = await _resolve_visible_template(db, org_id, template_id)
    files = await _load_template_files(db, ot.id)
    blob = write_zip(_build_manifest(ot, bundled=True), files)
    return Response(
        content=blob,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{ot.slug}.nexus-bundle.zip"',
            "Content-Length": str(len(blob)),
        },
    )


@org_templates_router.post("/templates/import", status_code=201)
async def import_org_template(
    payload: TemplateImportRequest,
    org_id: int,
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """YAML-Export als neues Org-Template importieren.

    Der Inhalt läuft durch dieselbe ``TemplateCreate``-Validierung wie
    der Builder — inklusive ``auto_volumes`` (keine Host-Pfade aus der
    Datei). Slug-Kollisionen werden mit ``-copy``-Suffix aufgelöst,
    reservierte System-Slugs mit ``-import``.
    """
    try:
        raw = yaml.safe_load(payload.yaml)
    except yaml.YAMLError as e:
        raise AppError("INVALID_YAML", f"YAML konnte nicht gelesen werden: {e}", 422)
    if not isinstance(raw, dict):
        raise AppError("INVALID_YAML", "YAML muss ein Objekt mit Template-Feldern sein", 422)

    raw.pop("nexus_template", None)
    # Nur bekannte Felder übernehmen — fremde Keys (volumes, org_id, …) verwerfen.
    data = {k: raw[k] for k in _EXPORT_FIELDS if k in raw}
    # Eine flache YAML hat kein Bundle — ein command_file könnte hier auf
    # nichts zeigen und würde beim ZIP-Export ein kaputtes Archiv erzeugen.
    data.pop("command_file", None)

    data["slug"] = await _free_slug(db, org_id, str(data.get("slug") or ""))
    data["visibility"] = "private"

    try:
        parsed = TemplateCreate(**data)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", []))
        raise AppError(
            "INVALID_TEMPLATE",
            f"Template-Datei ungültig ({loc}): {first.get('msg', 'Validierungsfehler')}",
            422,
        )

    kwargs = _payload_to_orm_kwargs(parsed, auto_volumes=True)
    ot = OrgTemplate(org_id=org_id, created_by=user.id, version=1, **kwargs)
    db.add(ot)
    await db.commit()
    await db.refresh(ot)
    return _serialize_db_template(ot, scope="org")


@org_templates_router.post("/templates/import-bundle", status_code=201)
async def import_org_template_bundle(
    org_id: int,
    file: UploadFile = File(..., description="Bundle-ZIP (template.yaml + Dateien)"),
    user: User = Depends(get_current_user),
    _: Any = Depends(require("template.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bundle-ZIP als neues Org-Template importieren.

    Ablauf: ZIP entpacken und härten (``services/template_bundle``) →
    ``command_file``/``{{file:…}}`` zu ``command_template`` auflösen →
    dieselbe ``TemplateCreate``-Validierung wie im Builder → Dateien in
    ``template_files``.

    Wie beim YAML-Import: Import ist immer ``private``, Volumes werden
    serverseitig abgeleitet, Slug-Kollisionen bekommen ``-copy``.
    """
    blob = await file.read(MAX_ZIP_BYTES + 1)
    if len(blob) > MAX_ZIP_BYTES:
        raise AppError(
            "BUNDLE_TOO_LARGE",
            f"ZIP zu groß (max. {MAX_ZIP_BYTES // 1024} KiB)",
            413,
        )

    try:
        manifest_yaml, files = read_zip(blob)
    except BundleError as exc:
        raise AppError("INVALID_BUNDLE", str(exc), 422) from exc

    try:
        raw = yaml.safe_load(manifest_yaml)
    except yaml.YAMLError as exc:
        raise AppError("INVALID_YAML", f"template.yaml unlesbar: {exc}", 422) from exc
    if not isinstance(raw, dict):
        raise AppError(
            "INVALID_YAML", "template.yaml muss ein Objekt mit Template-Feldern sein", 422
        )

    raw.pop("nexus_template", None)
    data = {k: raw[k] for k in _EXPORT_FIELDS if k in raw}

    try:
        resolve_command(data, files)
    except BundleError as exc:
        raise AppError("INVALID_BUNDLE", str(exc), 422) from exc

    data["slug"] = await _free_slug(db, org_id, str(data.get("slug") or ""))
    data["visibility"] = "private"

    try:
        parsed = TemplateCreate(**data)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", []))
        raise AppError(
            "INVALID_TEMPLATE",
            f"template.yaml ungültig ({loc}): {first.get('msg', 'Validierungsfehler')}",
            422,
        )

    kwargs = _payload_to_orm_kwargs(parsed, auto_volumes=True)
    ot = OrgTemplate(org_id=org_id, created_by=user.id, version=1, **kwargs)
    db.add(ot)
    await db.flush()
    await _replace_template_files(db, ot.id, files)
    await db.commit()
    await db.refresh(ot)

    result = _serialize_db_template(ot, scope="org")
    result["files"] = sorted(files)
    return result


@org_templates_router.get("/templates/{template_id}/files")
async def list_template_files(
    org_id: int,
    template_id: int,
    user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(get_org_membership),
    _: Any = Depends(require("template.view")),  # S8
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bundle-Dateien eines Templates auflisten (Pfad + Inhalt).

    Damit man im Panel sehen kann, was ein Template mitbringt, ohne es
    erst herunterladen zu müssen.
    """
    ot = await _resolve_visible_template(db, org_id, template_id)
    files = await _load_template_files(db, ot.id)
    return {
        "template_id": ot.id,
        "slug": ot.slug,
        "command_file": ot.command_file,
        "files": [
            {"path": path, "size": len(content), "content": content}
            for path, content in sorted(files.items())
        ],
    }


# Admin-Router fuer Template-Wartung (Super Admin)
admin_router = APIRouter(prefix="/api/admin/templates", tags=["Admin Templates"])


def _require_super_admin(user: User) -> None:
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise AppError("FORBIDDEN", "Nur Super Admins haben Zugriff", 403)


@admin_router.post("", status_code=201)
async def admin_create_template(
    payload: TemplateAdminCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """System- oder Marketplace-Template anlegen (Super-Admin)."""
    _require_super_admin(user)

    # System-Templates leben unter (org_id=NULL, slug)
    duplicate = (
        await db.execute(
            select(OrgTemplate).where(
                OrgTemplate.org_id.is_(None), OrgTemplate.slug == payload.slug
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise AppError(
            "CONFLICT", f"System-Template '{payload.slug}' existiert bereits", 409
        )

    # Admin darf Volumes pflegen (System-Templates wie Minecraft brauchen mehrere)
    kwargs = _payload_to_orm_kwargs(payload, auto_volumes=False)
    ot = OrgTemplate(
        org_id=None,
        created_by=user.id,
        version=1,
        **kwargs,
    )
    db.add(ot)
    await db.commit()
    await db.refresh(ot)
    return _serialize_db_template(ot, scope="global")


@admin_router.put("/{template_id}")
async def admin_update_template(
    payload: TemplateAdminUpdate,
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """System-/Marketplace-Template editieren (Super-Admin)."""
    _require_super_admin(user)

    ot = (
        await db.execute(
            select(OrgTemplate).where(OrgTemplate.id == template_id)
        )
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Template", template_id)

    _apply_update(ot, payload, auto_volumes=False)
    await db.commit()
    await db.refresh(ot)
    scope = "global" if ot.org_id is None else "org"
    return _serialize_db_template(ot, scope=scope)


@admin_router.delete("/{template_id}", status_code=204)
async def admin_delete_template(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """System-Template löschen (Super-Admin).

    Bricht ab, falls Server irgendeiner Org dieses Slug verwenden.
    """
    _require_super_admin(user)

    ot = (
        await db.execute(
            select(OrgTemplate).where(OrgTemplate.id == template_id)
        )
    ).scalar_one_or_none()
    if ot is None:
        raise NotFoundError("Template", template_id)

    from app.models.server import Server

    server_count = (
        await db.execute(
            select(Server).where(Server.template_name == ot.slug).limit(1)
        )
    ).first()
    if server_count is not None:
        raise AppError(
            "CONFLICT",
            "Template wird noch verwendet. Server zuerst migrieren oder löschen.",
            409,
        )

    await db.delete(ot)
    await db.commit()


@admin_router.post("/reload")
async def reload_template_cache(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Template-YAML-Cache leeren und neu laden. Nur Super Admin.

    Hinweis: Der DB-Seed wird **nicht** automatisch erneut ausgeführt —
    dafür den Backend-Container neu starten oder
    ``seed_system_templates(session)`` separat aufrufen.
    """
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise AppError("FORBIDDEN", "Nur Super Admins haben Zugriff", 403)
    count = reload_templates()
    return {"reloaded": True, "count": count}


# Export für main.py — bestehender Mount-Pfad bleibt
router = org_templates_router
