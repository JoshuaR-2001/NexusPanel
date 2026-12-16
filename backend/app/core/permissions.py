"""Rollen- und Berechtigungs-System (April 2026 - neu).

Zentrale Permission-Resolution:
- `resolve_permissions(db, user, org_id)` — einzige Quelle für effektive Permissions.
- `require(permission)` — FastAPI-Dependency für Endpoints.
- Super-Admin-Bypass an genau einer Stelle (resolve_permissions, allererster Check).
- Impersonation: Super-Admin kann via signiertem HttpOnly-Cookie `nx_impersonate`
  (gesetzt via `POST /api/auth/impersonate`) in eine Rolle schlüpfen —
  read-only (Schreib-Operationen ignorieren die Impersonation). TTL 30 Min,
  Ablauf server-seitig erzwungen (D2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterable

from fastapi import Depends, HTTPException, Request
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, joinedload

from app.core.errors import PermissionDeniedError
from app.models.base import get_db
from app.models.organization import OrgMembership
# D2: Aliasing. Weiter unten in dieser Datei existiert ein Legacy-Alias
# `class OrgRole(StrEnum)` (Slugs owner/admin/member), den die anderen
# API-Module noch importieren. Ohne Alias hier würde das die Model-Klasse
# überschreiben und `select(OrgRole)` in _load_role_with_permissions
# gegen den StrEnum laufen (ArgumentError). Der Bug war latent, weil vor D2
# der Impersonation-Codepfad in resolve_permissions nie ausgelöst wurde —
# jetzt, wo der Cookie tatsächlich eine role_id liefert, wird er sichtbar.
from app.models.org_role import OrgRole as _OrgRoleModel, OrgRolePermission
from app.models.user import User


# ============================================================
# Konstanten
# ============================================================

class GlobalRole(StrEnum):
    SUPER_ADMIN = "super_admin"
    SUPER_MOD = "super_mod"
    USER = "user"


# Slugs der System-Rollen (read-only, jede Org bekommt diese drei automatisch)
SYSTEM_ROLE_OWNER = "owner"
SYSTEM_ROLE_ADMIN = "admin"
SYSTEM_ROLE_MEMBER = "member"


# Permission-Katalog (Single source of truth)
AVAILABLE_PERMISSIONS: dict[str, str] = {
    # Server
    "server.view": "Server ansehen",
    "server.create": "Neue Server erstellen",
    "server.edit": "Server-Konfiguration ändern",
    "server.delete": "Server löschen",
    "server.start": "Server starten",
    "server.stop": "Server stoppen",
    "server.restart": "Server neustarten",
    "server.logs": "Logs einsehen",
    "server.console": "Console-Befehle ausführen",
    "server.console.read": "Console nur lesen",
    "server.files": "Dateiverwaltung",
    "server.backups": "Backups verwalten",
    "server.schedules": "Zeitpläne verwalten",
    # Mods / Spieler
    "mod.view": "Mods/Plugins ansehen",
    "mod.manage": "Mods/Plugins verwalten",
    "player.kick": "Spieler kicken",
    "player.ban": "Spieler bannen",
    "player.warn": "Spieler verwarnen",
    # Mitglieder
    "member.view": "Mitgliederliste sehen",
    "member.invite": "Einladungen versenden",
    "member.remove": "Mitglieder entfernen",
    # Rollen
    "role.view": "Rollen sehen",
    "role.assign": "Rollen zuweisen",
    "role.create": "Neue Rollen erstellen",
    "role.edit": "Rollen bearbeiten",
    "role.delete": "Rollen löschen",
    # Tickets
    "ticket.view": "Tickets ansehen",
    "ticket.reply": "Tickets beantworten",
    "ticket.manage": "Tickets verwalten",
    # Billing
    "billing.view": "Abrechnung ansehen",
    "billing.manage": "Abrechnung verwalten",
    # Org
    "org.settings.view": "Org-Einstellungen ansehen",
    "org.settings": "Org-Einstellungen ändern",
    "org.delete": "Org löschen",
    "org.transfer": "Org übertragen",
    # Templates (Builder, ADR 0002)
    "template.view": "Templates ansehen",
    "template.manage": "Templates anlegen, bearbeiten und löschen",
    # Discord (2026-07-25). ACHTUNG: Wer das Recht hat, kann über ein
    # Rollen-Mapping Mitgliedschaften erzeugen. Die Mapping-API begrenzt das
    # Ziel deshalb auf Rollen unterhalb des eigenen Rangs (siehe api/discord.py).
    "org.discord": "Discord-Anbindung und Rollen-Mapping verwalten",
}


# ------------------------------------------------------------
# Default-Rollen-Definitionen (System + Templates)
# ------------------------------------------------------------

@dataclass(frozen=True)
class RoleDefinition:
    slug: str
    name: str
    description: str
    rank: int
    color: str
    permissions: tuple[str, ...]  # tuple statt list für hashability
    kind: str  # "system" oder "template"


# System-Rollen — werden in jeder Org als read-only angelegt
SYSTEM_ROLES: tuple[RoleDefinition, ...] = (
    RoleDefinition(
        slug=SYSTEM_ROLE_OWNER, name="Owner",
        description="Vollzugriff auf alles in der Organisation",
        rank=100, color="#1F2937",
        permissions=("*",),
        kind="system",
    ),
    RoleDefinition(
        slug=SYSTEM_ROLE_ADMIN, name="Admin",
        description="Vollzugriff außer Org-Lebenszyklus",
        rank=80, color="#7C3AED",
        permissions=tuple(p for p in AVAILABLE_PERMISSIONS if p not in {"org.delete", "org.transfer", "billing.manage"}),
        kind="system",
    ),
    RoleDefinition(
        slug=SYSTEM_ROLE_MEMBER, name="Mitglied",
        description="Standardrolle für neue Mitglieder",
        rank=10, color="#64748B",
        permissions=("server.view", "server.logs", "member.view", "role.view", "mod.view", "template.view"),
        kind="system",
    ),
)


# Template-Rollen — beim Org-Create vorausgefüllt, editierbar
TEMPLATE_ROLES: tuple[RoleDefinition, ...] = (
    RoleDefinition(
        slug="co_admin", name="Co-Admin",
        description="Zweite Vertrauensperson, ohne Finanz-/Personalentscheidungen",
        rank=70, color="#C0392B",
        permissions=(
            "server.view", "server.create", "server.edit", "server.delete",
            "server.start", "server.stop", "server.restart", "server.console",
            "server.logs", "server.files", "server.backups", "server.schedules",
            "mod.view", "mod.manage", "player.kick", "player.ban", "player.warn",
            "member.view", "member.invite",
            "role.view", "role.create", "role.edit", "role.assign",
            "ticket.view", "ticket.reply", "ticket.manage",
            "org.settings",
            "template.view", "template.manage",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="operator", name="Operator",
        description="Tägliche Server-Operations",
        rank=60, color="#E67E22",
        permissions=(
            "server.view", "server.start", "server.stop", "server.restart",
            "server.console", "server.logs", "server.files", "server.backups",
            "server.schedules",
            "mod.view", "mod.manage",
            "player.kick", "player.ban", "player.warn",
            "member.view", "ticket.view", "ticket.reply",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="moderator", name="Moderator",
        description="Spieler-Moderation",
        rank=50, color="#9B59B6",
        permissions=(
            "server.view", "server.logs", "server.console",
            "mod.view", "mod.manage",
            "player.kick", "player.ban", "player.warn",
            "member.view", "ticket.view", "ticket.reply",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="builder", name="Builder",
        description="Konfiguration, Mods, Welt-/Datei-Arbeit",
        rank=50, color="#1ABC9C",
        permissions=(
            "server.view", "server.edit", "server.files", "server.backups",
            "server.schedules", "server.start", "server.stop", "server.restart",
            "server.logs",
            "mod.view", "mod.manage",
            "member.view", "role.view",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="developer", name="Developer",
        description="Plugin-/Mod-Entwicklung mit Test-Servern",
        rank=50, color="#2ECC71",
        permissions=(
            "server.view", "server.create", "server.edit", "server.start",
            "server.stop", "server.restart", "server.console", "server.logs",
            "server.files", "server.backups", "server.schedules",
            "mod.view", "mod.manage",
            "member.view", "role.view",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="support", name="Support",
        description="First-Level-Support, lesen und antworten",
        rank=40, color="#3498DB",
        permissions=(
            "server.view", "server.logs", "server.console.read",
            "mod.view", "member.view",
            "ticket.view", "ticket.reply",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="billing", name="Billing",
        description="Abrechnung, ohne Server-Zugriff",
        rank=40, color="#F39C12",
        permissions=(
            "org.settings.view", "billing.view", "billing.manage",
            "member.view",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="viewer", name="Viewer",
        description="Read-only ohne Schreibrechte",
        rank=20, color="#95A5A6",
        permissions=(
            "server.view", "server.logs",
            "mod.view", "member.view",
        ),
        kind="template",
    ),
    RoleDefinition(
        slug="guest", name="Gast",
        description="Temporärer / eingeschränkter Zugriff",
        rank=5, color="#7F8C8D",
        permissions=("server.view",),
        kind="template",
    ),
)


def all_default_roles() -> tuple[RoleDefinition, ...]:
    return SYSTEM_ROLES + TEMPLATE_ROLES


# ============================================================
# PermissionSet
# ============================================================

@dataclass
class PermissionSet:
    """Effektive Permissions eines Users in einer Org."""
    permissions: frozenset[str] = field(default_factory=frozenset)
    is_super_admin: bool = False
    is_owner: bool = False  # abgeleitet aus role.slug == 'owner'
    role_slug: str | None = None
    role_id: int | None = None
    role_rank: int = 0
    impersonating: bool = False  # Wenn Super-Admin gerade eine Rolle simuliert

    def has(self, permission: str) -> bool:
        if self.is_super_admin and not self.impersonating:
            return True
        if "*" in self.permissions:
            return True
        return permission in self.permissions

    def has_any(self, perms: Iterable[str]) -> bool:
        return any(self.has(p) for p in perms)

    def to_dict(self) -> dict:
        # Legacy-Mapping für altes Frontend, das nur 'owner|admin|member' kennt
        if self.role_slug in ("owner", "admin", "member"):
            legacy = self.role_slug
        elif self.role_slug is None:
            legacy = None
        else:
            legacy = "member"
        return {
            "permissions": sorted(self.permissions) if "*" not in self.permissions else ["*"],
            "is_super_admin": self.is_super_admin,
            "is_owner": self.is_owner,
            "role_slug": self.role_slug,
            "role_id": self.role_id,
            "role_rank": self.role_rank,
            "impersonating": self.impersonating,
            "legacy_role": legacy,
        }


PERMISSION_SET_ALL = PermissionSet(permissions=frozenset({"*"}), is_super_admin=True, is_owner=True, role_rank=999)


def assert_role_manageable(perms: "PermissionSet", role, what: str) -> None:
    """Rang-Schranke gegen Eskalation: `role` muss strikt unter dem Rang des
    Aufrufers liegen. Owner und Super-Admin sind ausgenommen (sie stehen über
    allen Org-Rängen). Spiegelt `organizations._assert_rank_below`, damit auch
    der Rollen-Router (`api/roles.py`) dieselbe Schranke nutzt.
    """
    if perms.is_super_admin or perms.is_owner:
        return
    if role.rank >= perms.role_rank:
        raise PermissionDeniedError(
            f"{what}: Die Rolle '{role.name}' ist mindestens so hoch wie deine "
            "eigene Rolle"
        )


def validate_grantable_permissions(perms: "PermissionSet", requested: Iterable[str]) -> None:
    """Guard gegen Rechte-Eskalation beim Anlegen/Ändern von Rollen (K2/K3/M3).

    - ``*`` ist niemals einer Rolle zuweisbar (nur der globale Super-Admin-Bypass
      trägt die Wildcard — sie darf nicht in eine Org-Rolle wandern).
    - Es sind ausschließlich Berechtigungen aus ``AVAILABLE_PERMISSIONS`` erlaubt.
    - Wer nicht Owner/Super-Admin ist, darf nur Berechtigungen vergeben, die er
      selbst besitzt — sonst könnte ein Co-Admin eine Rolle über die eigenen
      Rechte hinaus ausstatten.
    """
    requested = list(requested)
    if "*" in requested:
        raise PermissionDeniedError(
            "Die Wildcard-Berechtigung '*' kann keiner Rolle zugewiesen werden"
        )
    unknown = sorted({p for p in requested if p not in AVAILABLE_PERMISSIONS})
    if unknown:
        raise PermissionDeniedError(
            "Unbekannte Berechtigungen: " + ", ".join(unknown)
        )
    if perms.is_super_admin or perms.is_owner:
        return
    missing = sorted({p for p in requested if not perms.has(p)})
    if missing:
        raise PermissionDeniedError(
            "Du kannst nur Berechtigungen vergeben, die du selbst besitzt. "
            "Fehlend: " + ", ".join(missing)
        )


# ============================================================
# Resolver
# ============================================================

def restrict_to_api_key(perms: PermissionSet, context) -> PermissionSet:
    """Beschneidet effektive Permissions auf die Scopes eines API-Schlüssels.

    Ergebnis = (Rechte der Rolle) ∩ (Permissions der Scopes) − NEVER_GRANTED.
    Super-Admin und Owner verlieren ihren Bypass: `is_super_admin`/`is_owner`
    stehen auf False, sonst würde `PermissionSet.has` die Schnittmenge
    ignorieren. Die Org-Bindung prüft schon die Auth-Abhängigkeit
    (services/api_keys.py), weil Aufrufer hier für Super-Admins oft `org_id=0`
    übergeben.
    """
    allowed = context.allowed_permissions()
    if perms.is_super_admin or "*" in perms.permissions:
        effective = allowed
    else:
        effective = perms.permissions & allowed
    return PermissionSet(
        permissions=frozenset(effective),
        is_super_admin=False,
        is_owner=False,
        role_slug=perms.role_slug,
        role_id=perms.role_id,
        role_rank=perms.role_rank,
        impersonating=False,
    )


async def resolve_permissions(
    db: AsyncSession,
    user: User,
    org_id: int,
    impersonate_role_id: int | None = None,
) -> PermissionSet:
    """Effektive Permissions ermitteln.

    Reihenfolge:
      1. Super-Admin ohne Impersonation → ALL
      2. Super-Admin MIT Impersonation → Permissions der angegebenen Rolle (read-only)
      3. Echte Membership → Permissions der zugewiesenen Rolle
      4. Sonst → leer

    Kam der Request mit einem API-Schlüssel (`user.api_key_context`), wird
    das Ergebnis zusätzlich auf dessen Scopes beschnitten — ohne Ausnahme.
    """
    perms = await _resolve_role_permissions(db, user, org_id, impersonate_role_id)
    context = getattr(user, "api_key_context", None)
    if context is not None:
        return restrict_to_api_key(perms, context)
    return perms


async def _resolve_role_permissions(
    db: AsyncSession,
    user: User,
    org_id: int,
    impersonate_role_id: int | None = None,
) -> PermissionSet:
    """Permissions aus globaler Rolle/Membership (ohne API-Schlüssel-Schranke)."""
    # 1. Super-Admin Bypass
    if user.global_role == GlobalRole.SUPER_ADMIN.value:
        if impersonate_role_id is None:
            return PermissionSet(
                permissions=frozenset({"*"}),
                is_super_admin=True,
                is_owner=True,
                role_slug=SYSTEM_ROLE_OWNER,
                role_rank=999,
            )
        # 2. Impersonation: Permissions der echten Rolle laden
        role = await _load_role_with_permissions(db, impersonate_role_id, org_id)
        if role is None:
            return PERMISSION_SET_ALL  # Fallback: ungültige Role-ID → kein Bypass-Verlust
        perms = frozenset(p.permission for p in role.permissions)
        return PermissionSet(
            permissions=perms,
            is_super_admin=True,
            is_owner=(role.slug == SYSTEM_ROLE_OWNER),
            role_slug=role.slug,
            role_id=role.id,
            role_rank=role.rank,
            impersonating=True,
        )

    # 3. Membership laden (mit Rolle und Rechten, je Anfrage einmal)
    membership = await load_membership(db, user.id, org_id)
    if membership is None:
        return PermissionSet()

    role = membership.role
    if role is None or role.org_id != org_id:
        return PermissionSet()

    perms = frozenset(p.permission for p in role.permissions)
    return PermissionSet(
        permissions=perms,
        is_super_admin=False,
        is_owner=(role.slug == SYSTEM_ROLE_OWNER),
        role_slug=role.slug,
        role_id=role.id,
        role_rank=role.rank,
    )


async def check_permission_async(
    db: AsyncSession,
    user: User,
    org_id: int,
    permission: str,
) -> PermissionSet:
    """Zentrale Permission-Prüfung (D1).

    Vorher hatten `containers.py`, `backups.py`, `files.py`, `runners.py`,
    `palworld.py` jeweils eine eigene `_check_perm_async`-Kopie, die
    `assigned_role_id`/`legacy_role`-Shims und `has_permission_db` kombinierte —
    fünf leicht divergierende Codepfade für dieselbe Frage. Neuer Weg: alle
    Aufrufer delegieren hierhin, die eigentliche Prüfung läuft über
    `resolve_permissions` (Membership + Rolle + Permissions in einem Query).
    Damit verhalten sich alle API-Module identisch, und
    die alten Backwards-compat-Properties (`is_owner`, `legacy_role`) an
    `OrgMembership` werden nicht mehr für Sicherheitsentscheidungen benutzt.

    Für Super-Admins ohne Membership (Bypass-Fall) darf `org_id=0` übergeben
    werden — `resolve_permissions` gibt in diesem Fall PERMISSION_SET_ALL
    zurück, ohne die Org zu laden.

    Impersonation wird hier bewusst NICHT ausgewertet — dafür ist die
    FastAPI-Dependency `require()` zuständig (dort steht der Request-Header
    zur Verfügung). Diese Funktion ist für explizite Aufrufe im Endpoint-
    Body gedacht, wo Impersonation ohnehin nicht greifen soll.
    """
    perms = await resolve_permissions(db, user, org_id)
    if not perms.has(permission):
        raise PermissionDeniedError(f"Berechtigung fehlt: {permission}")
    return perms


async def _load_role_with_permissions(
    db: AsyncSession, role_id: int, org_id: int
) -> "_OrgRoleModel | None":
    result = await db.execute(
        select(_OrgRoleModel)
        .where(_OrgRoleModel.id == role_id, _OrgRoleModel.org_id == org_id)
        .options(joinedload(_OrgRoleModel.permissions))
    )
    return result.unique().scalar_one_or_none()


# Schlüssel in `AsyncSession.info`: nur `get_db` legt ihn an, also merkt sich
# nur eine HTTP-Anfrage Mitgliedschaften. WebSocket- und Hintergrund-Sitzungen
# leben länger und laden deshalb jedes Mal neu.
MEMBERSHIP_CACHE = "mitgliedschaften"


@event.listens_for(Session, "after_flush")
def _membership_cache_leeren(session, _flush_context) -> None:
    # Jede Schreiboperation in der Anfrage kann Rolle oder Mitgliedschaft
    # geändert haben — danach wieder aus der Datenbank lesen.
    if cache := session.info.get(MEMBERSHIP_CACHE):
        cache.clear()


async def load_membership(db: AsyncSession, user_id: int, org_id: int) -> OrgMembership | None:
    """Mitgliedschaft samt Rolle und Rechten in einer Abfrage, innerhalb einer
    Anfrage nur einmal (geteilt von `get_org_membership` und `resolve_permissions`)."""
    cache = db.info.get(MEMBERSHIP_CACHE)
    key = (user_id, org_id)
    if cache is not None and key in cache and not (db.new or db.dirty or db.deleted):
        return cache[key]
    result = await db.execute(
        select(OrgMembership)
        .where(OrgMembership.user_id == user_id, OrgMembership.org_id == org_id)
        .options(joinedload(OrgMembership.role).joinedload(_OrgRoleModel.permissions))
        # Schon geladene Objekte auffrischen: nach einem Rollenwechsel in
        # derselben Sitzung zeigt `membership.role` sonst noch die alte Rolle.
        .execution_options(populate_existing=True)
    )
    membership = result.unique().scalar_one_or_none()
    if cache is not None:
        cache[key] = membership
    return membership


# ============================================================
# FastAPI-Dependencies
# ============================================================

# Header-Name für Impersonation (Legacy, D2: Header wird ignoriert)
IMPERSONATE_HEADER = "X-Impersonate-Role"

# Server-seitiger HttpOnly-Cookie mit signiertem {role_id, org_id, exp}-Payload.
# Setzen und Ablauf werden ausschließlich vom Backend gesteuert (siehe
# api/auth.py::impersonate_start / impersonate_stop). Der Client kann den
# Cookie nicht selbst setzen und nicht länger halten als die TTL erlaubt.
IMPERSONATE_COOKIE = "nx_impersonate"

# HTTP-Methoden, die als Schreib-Operation gelten (Impersonation greift dort nicht)
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _read_impersonate_cookie(request: Request, org_id: int) -> int | None:
    """D2: Impersonation-Cookie lesen, verifizieren, org_id-Match prüfen.

    Rückgabewert ist die Role-ID, wenn der Cookie
      - existiert,
      - eine gültige HMAC-Signatur hat,
      - nicht abgelaufen ist,
      - für die angefragte Org gilt (verhindert Cross-Org-Impersonation).
    Sonst None.
    """
    cookie_value = request.cookies.get(IMPERSONATE_COOKIE)
    if not cookie_value:
        return None
    # Lokaler Import: api.auth importiert permissions → sonst Zyklus
    from app.api.auth import _verify_impersonate
    payload = _verify_impersonate(cookie_value)
    if payload is None:
        return None
    if payload["org_id"] != org_id:
        return None
    return payload["role_id"]


async def get_current_user_dep():
    """Re-export, vermeidet zirkulären Import (siehe core.dependencies)."""
    from app.core.dependencies import get_current_user
    return get_current_user


def require(permission: str):
    """FastAPI-Dependency, die eine Permission im aktuellen Org-Kontext erzwingt.

    Erwartet `org_id` als Path-Parameter.

    Impersonation (D2): kommt aus dem signierten HttpOnly-Cookie
    `nx_impersonate` (siehe api/auth.py). Der Header `X-Impersonate-Role`
    wird nicht mehr akzeptiert — er stand rein in Client-Kontrolle und
    hatte kein Server-Timeout. Impersonation greift weiterhin nur bei
    Super-Admin und nur auf Read-Methoden.
    """
    from app.core.dependencies import get_current_user

    async def _dep(
        request: Request,
        org_id: int,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> PermissionSet:
        impersonate_id: int | None = None
        if user.global_role == GlobalRole.SUPER_ADMIN.value \
                and request.method.upper() not in WRITE_METHODS:
            impersonate_id = _read_impersonate_cookie(request, org_id)

        perms = await resolve_permissions(db, user, org_id, impersonate_role_id=impersonate_id)
        if not perms.has(permission):
            raise PermissionDeniedError(f"Berechtigung fehlt: {permission}")
        return perms

    return _dep


def require_membership():
    """Reine Membership-Prüfung ohne spezifische Permission (Super-Admin immer ok)."""
    from app.core.dependencies import get_current_user

    async def _dep(
        request: Request,
        org_id: int,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> PermissionSet:
        impersonate_id: int | None = None
        if user.global_role == GlobalRole.SUPER_ADMIN.value \
                and request.method.upper() not in WRITE_METHODS:
            impersonate_id = _read_impersonate_cookie(request, org_id)

        perms = await resolve_permissions(db, user, org_id, impersonate_role_id=impersonate_id)
        if user.global_role != GlobalRole.SUPER_ADMIN.value and perms.role_id is None and not perms.impersonating:
            raise PermissionDeniedError("Kein Mitglied dieser Organisation")
        return perms

    return _dep


# ============================================================
# Audit
# ============================================================

# ============================================================
# Backwards-Compat Shims (für nicht refactorierte Endpoints)
# Diese Funktionen werden in einem späteren Cleanup entfernt.
# ============================================================

class OrgRole(StrEnum):
    """Deprecated: alte StrEnum für Legacy-Code-Pfade.

    Neue Code-Stellen sollen Slug-Strings ('owner','admin','member') direkt
    verwenden oder über `resolve_permissions` arbeiten.
    """
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


def _legacy_permissions_for_slug(slug: str) -> set[str]:
    """Liefert die Default-Permissions einer System-Rolle aus den Definitionen."""
    for r in SYSTEM_ROLES:
        if r.slug == slug:
            return set(r.permissions)
    return set()


# Alter Map-Style für Code, der direkt darauf zugreift
LEGACY_ORG_PERMISSIONS: dict[OrgRole, set[str]] = {
    OrgRole.OWNER: _legacy_permissions_for_slug(SYSTEM_ROLE_OWNER),
    OrgRole.ADMIN: _legacy_permissions_for_slug(SYSTEM_ROLE_ADMIN),
    OrgRole.MEMBER: _legacy_permissions_for_slug(SYSTEM_ROLE_MEMBER),
}

GLOBAL_PERMISSIONS: dict[GlobalRole, set[str]] = {
    GlobalRole.SUPER_ADMIN: {"*"},
    GlobalRole.SUPER_MOD: {
        "server.view", "server.start", "server.stop", "server.restart",
        "server.logs", "server.console", "player.kick", "player.ban",
    },
    GlobalRole.USER: set(),
}


def has_permission(global_role, org_role, permission: str) -> bool:
    """Deprecated: alte Permission-Funktion. Nutzt nur enums + Legacy-Map."""
    gr = global_role.value if hasattr(global_role, "value") else global_role
    if gr == GlobalRole.SUPER_ADMIN.value:
        return True
    gp = GLOBAL_PERMISSIONS.get(GlobalRole(gr) if isinstance(gr, str) else gr, set())
    if "*" in gp or permission in gp:
        return True
    if org_role is not None:
        try:
            ro = OrgRole(org_role.value if hasattr(org_role, "value") else org_role)
            op = LEGACY_ORG_PERMISSIONS.get(ro, set())
            if "*" in op or permission in op:
                return True
        except ValueError:
            pass
    return False


def has_permission_db(global_role, is_owner: bool, role_permissions, permission: str) -> bool:
    """Deprecated: alte DB-basierte Permission-Funktion."""
    gr = global_role.value if hasattr(global_role, "value") else global_role
    if gr == GlobalRole.SUPER_ADMIN.value:
        return True
    if is_owner:
        return True
    if role_permissions:
        if "*" in role_permissions or permission in role_permissions:
            return True
    return False


# D1: Eine alte `check_permission_async(db, user_id: int, org_id, permission)`
# stand hier als Deprecated-Alias. Sie wurde durch die weiter oben definierte
# `check_permission_async(db, user: User, org_id, permission)` ersetzt und ist
# im Codebase nirgends mehr aufgerufen worden. Entfernt, um den Namenskonflikt
# zu vermeiden — sonst überschreibt Python die neue Signatur mit der alten.


# ============================================================
# Audit
# ============================================================

async def write_audit(
    db: AsyncSession,
    org_id: int,
    actor_user: User | None,
    action: str,
    target_user_id: int | None = None,
    target_role_id: int | None = None,
    details: dict | None = None,
    impersonating: bool = False,
) -> None:
    from app.models.org_role import OrgRoleAudit
    audit = OrgRoleAudit(
        org_id=org_id,
        actor_user_id=actor_user.id if actor_user else None,
        target_user_id=target_user_id,
        target_role_id=target_role_id,
        action=action,
        details=details,
        impersonating=impersonating,
    )
    db.add(audit)
    await db.flush()
