"""Discord-Mitglieder vorab ins Panel übernehmen.

Der Rollen-Sync (`discord_sync.py`) greift erst, wenn sich jemand **anmeldet**.
Dieser Service geht den umgekehrten Weg: er liest die Mitglieder eines
gebundenen Discord-Servers und legt für alle mit einer gemappten Rolle einen
Panel-Account **plus** Mitgliedschaft an — auch wenn die Person das Panel noch
nie geöffnet hat.

## Vorschau und Anwendung sind derselbe Code

`provision(..., dry_run=True)` durchläuft exakt dieselbe Logik wie der echte
Lauf und schreibt nur nichts. Zwei getrennte Implementierungen hätten
zwangsläufig irgendwann auseinandergelaufen — und eine Vorschau, die lügt, ist
schlimmer als keine.

## Platzhalter-E-Mail

`users.email` ist NOT NULL und unique, aber die Guild-Member-API von Discord
liefert **grundsätzlich keine** E-Mail-Adressen (die gibt es nur mit dem
OAuth-Einverständnis der Person selbst). Vorab angelegte Accounts bekommen
deshalb `discord-<snowflake>@discord.invalid`:

- eindeutig, weil die Snowflake eindeutig ist,
- klar als Platzhalter erkennbar,
- `.invalid` ist per RFC 2606 reserviert — dorthin kann nie versehentlich Mail
  zugestellt werden.

Meldet sich die Person später per Discord an, findet der Login-Flow sie über
`discord_id` und die Adresse bleibt, bis sie im Profil eine echte setzt.

## Schutzregeln (identisch zum Sync)

Übersprungen werden: Bots, Super-Admins, bestehende Owner-Mitgliedschaften,
per Einladung entstandene Mitgliedschaften (`discord_managed=0`) und Mappings
auf die Owner-Rolle. Der Lauf ist idempotent — ein zweiter Durchlauf ändert
nichts mehr.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.permissions import GlobalRole, SYSTEM_ROLE_OWNER
from app.models.discord import OrgDiscordGuild, OrgDiscordRoleMap
from app.models.org_role import OrgRole
from app.models.organization import OrgMembership
from app.models.user import User
from app.services import discord_api

logger = logging.getLogger(__name__)

# Obergrenze pro Lauf. Schützt davor, dass ein versehentlich zu breit
# gemapptes Rollen-Mapping (z. B. eine Rolle, die praktisch jeder hat) in einem
# Schritt hunderte Accounts erzeugt. Wird sie erreicht, bricht der Lauf
# kontrolliert ab und meldet es — der Rest kommt beim nächsten Durchlauf.
MAX_PER_RUN = 200

EMAIL_DOMAIN = "discord.invalid"


@dataclass
class Candidate:
    discord_id: str
    discord_name: str
    role_name: str | None = None
    # create_account | add_membership | update_membership | unchanged
    # | skipped_owner | skipped_manual | skipped_super_admin | skipped_owner_mapping
    action: str = "unchanged"
    existing_username: str | None = None
    previous_role_name: str | None = None


@dataclass
class ProvisionReport:
    dry_run: bool = True
    guild_name: str | None = None
    members_total: int = 0          # Mitglieder im Discord-Server (ohne Bots)
    members_truncated: bool = False  # Obergrenze der Mitgliederabfrage erreicht
    limit_reached: bool = False      # MAX_PER_RUN erreicht
    candidates: list[Candidate] = field(default_factory=list)

    def count(self, action: str) -> int:
        return sum(1 for c in self.candidates if c.action == action)

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "guild_name": self.guild_name,
            "members_total": self.members_total,
            "members_truncated": self.members_truncated,
            "limit_reached": self.limit_reached,
            "max_per_run": MAX_PER_RUN,
            "summary": {
                "create_account": self.count("create_account"),
                "add_membership": self.count("add_membership"),
                "update_membership": self.count("update_membership"),
                "unchanged": self.count("unchanged"),
                "skipped": sum(
                    1 for c in self.candidates if c.action.startswith("skipped_")
                ),
            },
            "candidates": [
                {
                    "discord_id": c.discord_id,
                    "discord_name": c.discord_name,
                    "role_name": c.role_name,
                    "action": c.action,
                    "existing_username": c.existing_username,
                    "previous_role_name": c.previous_role_name,
                }
                for c in self.candidates
            ],
        }


async def provision(
    db: AsyncSession,
    link: OrgDiscordGuild,
    *,
    dry_run: bool = True,
) -> ProvisionReport:
    """Mitglieder eines gebundenen Guilds übernehmen.

    Bei `dry_run=True` wird nichts geschrieben. Der Aufrufer ist für `commit`
    zuständig.
    """
    report = ProvisionReport(dry_run=dry_run, guild_name=link.guild_name)

    if not settings.discord_bot_enabled:
        raise discord_api.DiscordApiError("Discord-Bot ist nicht konfiguriert", 400)

    # Mappings dieser Bindung explizit laden, statt `link.role_maps` zu nutzen.
    # Die Relationship ist `selectin` und beim Laden über `select()` bereits da —
    # bei einem frisch per `db.add()` angehängten Objekt aber nicht, und der
    # Lazy-Load würde dann im Async-Kontext mit `MissingGreenlet` scheitern.
    # Ein eigener Query macht den Service unabhängig davon, wie der Aufrufer
    # die Bindung geladen hat.
    maps = list(
        (
            await db.execute(
                select(OrgDiscordRoleMap).where(
                    OrgDiscordRoleMap.guild_link_id == link.id
                )
            )
        ).scalars().all()
    )
    if not maps:
        return report

    role_ids = {m.org_role_id for m in maps}
    roles_by_id: dict[int, OrgRole] = {
        r.id: r
        for r in (
            await db.execute(
                select(OrgRole).where(
                    OrgRole.id.in_(role_ids), OrgRole.org_id == link.org_id
                )
            )
        ).scalars().all()
    }
    mapping: dict[str, OrgRole] = {}
    for m in maps:
        role = roles_by_id.get(m.org_role_id)
        if role is not None:
            mapping[m.discord_role_id] = role

    if not mapping:
        return report

    members = await discord_api.list_guild_members(link.guild_id)
    report.members_total = len(members)
    report.members_truncated = len(members) >= discord_api._MAX_MEMBERS

    changes = 0

    for member in members:
        # ---- passende NP-Rolle bestimmen: höchster Rang gewinnt ----
        hits = [mapping[rid] for rid in member["roles"] if rid in mapping]
        if not hits:
            continue
        target = max(hits, key=lambda r: (r.rank, -r.id))

        display = member["global_name"] or member["nick"] or member["username"] or f"discord_{member['discord_id']}"
        cand = Candidate(
            discord_id=member["discord_id"],
            discord_name=display,
            role_name=target.name,
        )

        # Ein Mapping auf die Owner-Rolle wird nie angewendet (zweite Schranke;
        # die Mapping-API lässt es ohnehin nicht zu).
        if target.slug == SYSTEM_ROLE_OWNER:
            cand.action = "skipped_owner_mapping"
            report.candidates.append(cand)
            continue

        user = (
            await db.execute(select(User).where(User.discord_id == member["discord_id"]))
        ).scalar_one_or_none()

        # ---- bestehender User ----
        if user is not None:
            cand.existing_username = user.username

            # Super-Admins haben absichtlich keine Mitgliedschaften
            # (Owner-Anzeige via resolve_permissions-Bypass) — nie anfassen.
            if user.global_role == GlobalRole.SUPER_ADMIN.value:
                cand.action = "skipped_super_admin"
                report.candidates.append(cand)
                continue

            membership = (
                await db.execute(
                    select(OrgMembership).where(
                        OrgMembership.user_id == user.id,
                        OrgMembership.org_id == link.org_id,
                    )
                )
            ).scalar_one_or_none()

            if membership is not None:
                current = await db.get(OrgRole, membership.role_id)
                if current is not None and current.slug == SYSTEM_ROLE_OWNER:
                    cand.action = "skipped_owner"
                    cand.previous_role_name = current.name
                    report.candidates.append(cand)
                    continue
                if not membership.discord_managed:
                    cand.action = "skipped_manual"
                    cand.previous_role_name = current.name if current else None
                    report.candidates.append(cand)
                    continue
                if membership.role_id == target.id:
                    cand.action = "unchanged"
                    report.candidates.append(cand)
                    continue

                cand.action = "update_membership"
                cand.previous_role_name = current.name if current else None
                if not dry_run:
                    membership.role_id = target.id
                changes += 1
                report.candidates.append(cand)
                if changes >= MAX_PER_RUN:
                    report.limit_reached = True
                    break
                continue

            # User existiert, ist aber noch nicht in dieser Org
            cand.action = "add_membership"
            if not dry_run:
                db.add(
                    OrgMembership(
                        user_id=user.id,
                        org_id=link.org_id,
                        role_id=target.id,
                        discord_managed=True,
                    )
                )
            changes += 1
            report.candidates.append(cand)
            if changes >= MAX_PER_RUN:
                report.limit_reached = True
                break
            continue

        # ---- neuer User ----
        cand.action = "create_account"
        if not dry_run:
            new_user = User(
                username=await _unique_username(db, display),
                email=f"discord-{member['discord_id']}@{EMAIL_DOMAIN}",
                # Kein nutzbares Passwort — Anmeldung ausschließlich über
                # Discord. Der Wert ist kein bcrypt-Hash und kann nie
                # verifizieren.
                password_hash="discord-managed",
                global_role="user",
                discord_id=member["discord_id"],
                discord_username=display[:64],
            )
            db.add(new_user)
            await db.flush()
            db.add(
                OrgMembership(
                    user_id=new_user.id,
                    org_id=link.org_id,
                    role_id=target.id,
                    discord_managed=True,
                )
            )
            cand.existing_username = new_user.username
        changes += 1
        report.candidates.append(cand)
        if changes >= MAX_PER_RUN:
            report.limit_reached = True
            break

    if not dry_run:
        logger.info(
            "Discord-Übernahme Org %s / Guild %s: %s neu, %s Mitgliedschaften, %s umgestuft",
            link.org_id, link.guild_id,
            report.count("create_account"),
            report.count("add_membership"),
            report.count("update_membership"),
        )

    return report


async def _unique_username(db: AsyncSession, wanted: str) -> str:
    """Freien Benutzernamen finden — `users.username` ist unique."""
    import secrets

    base = "".join(c for c in wanted if c.isalnum() or c in "-_.")[:40] or "discord"
    candidate = base
    for suffix in range(0, 100):
        if suffix:
            candidate = f"{base}{suffix}"
        exists = (
            await db.execute(select(User.id).where(User.username == candidate))
        ).scalar_one_or_none()
        if exists is None:
            return candidate
    return f"{base}-{secrets.token_hex(4)}"
