"""Discord-Rollen auf NexusPanel-Mitgliedschaften abbilden.

## Regelwerk (bewusst so und nicht anders)

Eine `OrgMembership` hat genau **eine** Rolle (`role_id` NOT NULL). Ein
Discord-User hat dagegen meist mehrere Rollen. Auflösung:

1. Alle Bindungen einer Org werden **zusammen** ausgewertet — eine Org darf
   mehrere Discord-Server gebunden haben.
2. Aus allen Treffern gewinnt die NP-Rolle mit dem **höchsten `rank`**
   (Owner=100 … Gast=5). Damit nutzt der Sync die Hierarchie, die im Panel
   schon existiert, und braucht keine zweite Konfigurationsebene.

## Was der Sync anfassen darf

| Ausgangslage | Aktion |
|---|---|
| keine Membership + Treffer | anlegen, `discord_managed=True` |
| `discord_managed=True` + Treffer | auf die Treffer-Rolle umstufen (auch abwärts) |
| `discord_managed=True` + kein Treffer | entziehen |
| `discord_managed=False` (per Einladung) | **nie anfassen**, Mapping ignoriert |
| Rolle `owner` | **nie anfassen**, in keine Richtung |
| User ist **Super-Admin** | **nie anfassen**, egal in welcher Org |

Die letzten beiden Zeilen sind die wichtigen. Ohne die Herkunftsprüfung würde
die erste Discord-Bindung einer Org jedes manuell eingeladene Mitglied
aussperren, das nicht im Discord-Server ist. Und ohne den Owner-Schutz könnte
sich eine Org komplett selbst aussperren, indem der Owner den Discord-Server
verlässt.

## Wann er läuft

Beim Discord-Login des Users und auf Knopfdruck in den Org-Einstellungen. Es
gibt keinen Hintergrund-Loop und keine Gateway-Verbindung — Rollenänderungen
in Discord wirken also erst beim nächsten Login bzw. Sync.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.config import settings
from app.core.permissions import GlobalRole, SYSTEM_ROLE_OWNER
from app.models.discord import OrgDiscordGuild
from app.models.org_role import OrgRole
from app.models.organization import Organization, OrgMembership
from app.models.user import User
from app.services import discord_api

logger = logging.getLogger(__name__)


@dataclass
class OrgSyncOutcome:
    """Was der Sync für eine einzelne Org getan hat."""

    org_id: int
    org_name: str | None = None
    # created | updated | removed | unchanged | skipped_manual | skipped_owner | error
    action: str = "unchanged"
    role_name: str | None = None
    previous_role_name: str | None = None
    detail: str | None = None


@dataclass
class SyncResult:
    outcomes: list[OrgSyncOutcome] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def changed(self) -> int:
        return sum(1 for o in self.outcomes if o.action in ("created", "updated", "removed"))

    def as_dict(self) -> dict:
        return {
            "changed": self.changed,
            "errors": self.errors,
            "orgs": [
                {
                    "org_id": o.org_id,
                    "org_name": o.org_name,
                    "action": o.action,
                    "role_name": o.role_name,
                    "previous_role_name": o.previous_role_name,
                    "detail": o.detail,
                }
                for o in self.outcomes
            ],
        }


async def sync_user(
    db: AsyncSession,
    user: User,
    *,
    only_org_id: int | None = None,
) -> SyncResult:
    """Mitgliedschaften eines Users aus seinen Discord-Rollen ableiten.

    `only_org_id` beschränkt den Lauf auf eine Org (für den Sync-Knopf in den
    Org-Einstellungen). Ohne Angabe werden alle Orgs mit aktiver Bindung
    ausgewertet (Login-Fall).

    Der Aufrufer ist für `commit` zuständig.
    """
    result = SyncResult()

    if not user.discord_id:
        return result

    # Super-Admins werden vom Sync NIE angefasst.
    #
    # Sie haben absichtlich gar keine Mitgliedschaften: `api/organizations.py::
    # create_org` legt für einen Super-Admin-Owner bewusst keine an, und
    # `resolve_permissions` gibt ihnen stattdessen einen Bypass mit
    # `role_slug="owner"`/`rank=999`. Die UI zeigt sie deshalb als Owner.
    #
    # Ohne diese Sperre sah der Sync „keine Mitgliedschaft + gemappte Rolle"
    # und legte eine echte Mitgliedschaft an — ab dann liest die UI diese Rolle
    # statt des Bypass, und der Super-Admin erscheint plötzlich als Operator
    # oder Mitglied. Genau das ist am 2026-07-25 passiert (Org 22). Der
    # Owner-Schutz weiter unten greift nur bei einer *bestehenden*
    # Owner-Mitgliedschaft und konnte den Fall „Owner ohne Mitgliedschaft"
    # nicht abdecken.
    #
    # Bewusst nur SUPER_ADMIN: Super-Mods haben keinen Bypass in
    # `resolve_permissions` und bekommen beim Org-Anlegen eine echte
    # Owner-Mitgliedschaft — für die greift der normale Owner-Schutz.
    if user.global_role == GlobalRole.SUPER_ADMIN.value:
        result.outcomes.append(
            OrgSyncOutcome(
                org_id=0,
                action="skipped_global_admin",
                detail="Super-Admins haben keine Org-Mitgliedschaften und werden nicht gesynct",
            )
        )
        return result

    if not settings.discord_bot_enabled:
        result.errors.append("Discord-Bot ist nicht konfiguriert")
        return result

    stmt = select(OrgDiscordGuild).where(OrgDiscordGuild.sync_enabled.is_(True))
    if only_org_id is not None:
        stmt = stmt.where(OrgDiscordGuild.org_id == only_org_id)
    links = list((await db.execute(stmt)).scalars().all())
    if not links:
        return result

    # Nach Org gruppieren: „höchster Rang gewinnt" muss über alle Bindungen
    # einer Org zusammen entschieden werden, nicht pro Bindung.
    by_org: dict[int, list[OrgDiscordGuild]] = {}
    for link in links:
        by_org.setdefault(link.org_id, []).append(link)

    # Member-Objekte pro Guild nur EINMAL holen, auch wenn mehrere Orgs
    # denselben Guild gebunden haben (der ausdrücklich erlaubte N:M-Fall).
    member_cache: dict[str, set[str] | None] = {}

    # Org-Namen vorab laden — im Async-Kontext darf die Relationship nicht
    # lazy nachgeladen werden (MissingGreenlet).
    org_names: dict[int, str] = dict(
        (
            await db.execute(
                select(Organization.id, Organization.name).where(
                    Organization.id.in_(by_org.keys())
                )
            )
        ).all()
    )

    for org_id, org_links in by_org.items():
        try:
            await _sync_one_org(
                db, user, org_id, org_links, member_cache, result,
                org_name=org_names.get(org_id),
            )
        except Exception as exc:  # eine kaputte Org darf die anderen nicht mitreißen
            logger.warning(
                "Discord-Sync für User %s / Org %s fehlgeschlagen: %s", user.id, org_id, exc
            )
            result.errors.append(f"Org {org_id}: {exc}")
            result.outcomes.append(OrgSyncOutcome(org_id=org_id, action="error", detail=str(exc)))

    return result


async def _guild_role_ids(
    link: OrgDiscordGuild,
    discord_user_id: str,
    cache: dict[str, set[str] | None],
) -> set[str] | None:
    """Rollen-IDs des Users in diesem Guild. None = kein Mitglied dort."""
    if link.guild_id in cache:
        return cache[link.guild_id]

    member = await discord_api.get_guild_member(link.guild_id, discord_user_id)
    role_ids = None if member is None else {str(r) for r in (member.get("roles") or [])}
    cache[link.guild_id] = role_ids
    return role_ids


async def _log_membership_change(
    db: AsyncSession,
    user: User,
    org_id: int,
    kind: str,
    *,
    role: OrgRole | None = None,
    previous_role: OrgRole | None = None,
) -> None:
    """Mitgliedschaftsänderung durch den Sync im Activity-Log festhalten.

    Der Sync ändert Mitgliedschaften ohne menschliches Zutun — ein Org-Owner
    konnte bisher nicht nachvollziehen, wann jemand über eine Discord-Rolle in
    seine Org gekommen (oder wieder herausgefallen) ist. `org_id` wird deshalb
    mitgeschrieben, denn nur damit taucht der Eintrag in der Org-Ansicht von
    `GET /api/activity?org_id=…` auf.

    Als handelnder `user_id` steht der **betroffene** User drin: einen Akteur
    gibt es nicht, und so sieht die Person die Änderung auch in ihrer eigenen
    Aktivitätsliste. `source` in den Details grenzt die Einträge von manuellen
    Rollenänderungen ab.

    Nur die drei schreibenden Zweige rufen das auf — `unchanged`,
    `skipped_manual`, `skipped_owner` und Fehler erzeugen bewusst **keinen**
    Eintrag, sonst stünde bei jedem Login jedes Nutzers eine Zeile im Log.
    """
    details: dict = {"source": "discord_sync"}
    if role is not None:
        details["role"] = role.name
    if previous_role is not None:
        details["previous_role"] = previous_role.name

    await log_activity(
        db,
        user.id,
        f"org.discord.member_{kind}",
        target_type="user",
        target_id=user.id,
        target_name=user.username,
        org_id=org_id,
        details=details,
    )


async def _sync_one_org(
    db: AsyncSession,
    user: User,
    org_id: int,
    links: list[OrgDiscordGuild],
    member_cache: dict[str, set[str] | None],
    result: SyncResult,
    org_name: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)

    # ---- 1. Treffer sammeln: welche NP-Rollen kommen in Frage? ----
    candidate_role_ids: set[int] = set()
    for link in links:
        try:
            role_ids = await _guild_role_ids(link, user.discord_id, member_cache)
        except Exception as exc:
            # Bot rausgeworfen, Token ungültig, Discord down: als Fehler an der
            # Bindung vermerken und diese Bindung überspringen. Wichtig: das
            # darf NICHT als „keine Rolle" gelten, sonst entzieht ein
            # Discord-Ausfall Mitgliedschaften.
            link.last_sync_error = str(exc)[:300]
            raise

        link.last_sync_error = None
        link.last_sync_at = now

        if not role_ids:
            continue
        for mapping in link.role_maps:
            if mapping.discord_role_id in role_ids:
                candidate_role_ids.add(mapping.org_role_id)

    # ---- 2. Beste Rolle bestimmen (höchster rank) ----
    target_role: OrgRole | None = None
    if candidate_role_ids:
        target_role = (
            await db.execute(
                select(OrgRole)
                .where(OrgRole.id.in_(candidate_role_ids), OrgRole.org_id == org_id)
                .order_by(OrgRole.rank.desc(), OrgRole.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    # ---- 3. Mit dem Ist-Zustand abgleichen ----
    membership = (
        await db.execute(
            select(OrgMembership).where(
                OrgMembership.user_id == user.id,
                OrgMembership.org_id == org_id,
            )
        )
    ).scalar_one_or_none()

    def outcome(action: str, **kw) -> None:
        result.outcomes.append(
            OrgSyncOutcome(org_id=org_id, org_name=org_name, action=action, **kw)
        )

    # Owner bleibt Owner — in keine Richtung antasten.
    if membership is not None:
        current_role = await db.get(OrgRole, membership.role_id)
        if current_role is not None and current_role.slug == SYSTEM_ROLE_OWNER:
            outcome("skipped_owner", role_name=current_role.name,
                    detail="Owner-Mitgliedschaft wird vom Sync nie verändert")
            return

        # Per Einladung entstandene Mitgliedschaft: menschliche Entscheidung,
        # der Sync hält sich raus.
        if not membership.discord_managed:
            outcome(
                "skipped_manual",
                role_name=current_role.name if current_role else None,
                detail="Mitgliedschaft wurde manuell vergeben und bleibt unverändert",
            )
            return

    if target_role is None:
        if membership is None:
            outcome("unchanged", detail="Keine gemappte Discord-Rolle")
            return
        # discord_managed und kein Treffer mehr → entziehen
        previous = await db.get(OrgRole, membership.role_id)
        # Vor dem Löschen protokollieren: danach ist `membership.role_id` weg.
        await _log_membership_change(
            db, user, org_id, "remove", previous_role=previous,
        )
        await db.delete(membership)
        outcome(
            "removed",
            previous_role_name=previous.name if previous else None,
            detail="Keine gemappte Discord-Rolle mehr",
        )
        return

    # Ziel-Rolle darf nicht 'owner' sein — eine Discord-Rolle soll niemanden
    # zum Org-Owner machen. Die Mapping-API lässt das ohnehin nicht zu; hier
    # als zweite Schranke, falls ein Mapping aus einer Migration stammt.
    if target_role.slug == SYSTEM_ROLE_OWNER:
        outcome("skipped_owner", role_name=target_role.name,
                detail="Ein Mapping auf die Owner-Rolle wird ignoriert")
        return

    if membership is None:
        db.add(
            OrgMembership(
                user_id=user.id,
                org_id=org_id,
                role_id=target_role.id,
                discord_managed=True,
            )
        )
        await _log_membership_change(db, user, org_id, "add", role=target_role)
        outcome("created", role_name=target_role.name)
        return

    if membership.role_id != target_role.id:
        previous = await db.get(OrgRole, membership.role_id)
        membership.role_id = target_role.id
        await _log_membership_change(
            db, user, org_id, "update", role=target_role, previous_role=previous,
        )
        outcome(
            "updated",
            role_name=target_role.name,
            previous_role_name=previous.name if previous else None,
        )
        return

    outcome("unchanged", role_name=target_role.name)
