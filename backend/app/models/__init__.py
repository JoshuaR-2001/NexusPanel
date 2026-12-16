"""SQLAlchemy-Modelle für NexusPanel."""

from app.models.base import Base
from app.models.user import User
from app.models.organization import Organization, OrgMembership
from app.models.server import Server
from app.models.usage_record import UsageRecord
from app.models.org_template import OrgTemplate
from app.models.template_file import TemplateFile
from app.models.activity_log import ActivityLog
from app.models.backup import Backup
from app.models.schedule import Schedule
from app.models.org_invite import OrgInvite
from app.models.billing_settings import BillingSettings, OrgBillingSettings
from app.models.invoice import Invoice, InvoiceLine
from app.models.notification import Notification
from app.models.org_role import OrgRole, OrgRolePermission, OrgRoleAudit, OrgRoleKind
from app.models.runner import RunnerFile, RunnerEnv, RunnerConfig
from app.models.discord import OrgDiscordGuild, OrgDiscordRoleMap
from app.models.login_security import LoginAttempt, LoginLockout
from app.models.api_key import ApiKey, ApiKeyOrg
from app.models.node import MigrationLeftover, Node, OrgRegion, Region
# Ohne diese beiden scheitert die Mapper-Konfiguration von `User`, sobald jemand
# nur `app.models` importiert: die Beziehung `User.tickets` verweist auf `Ticket`,
# das dann nirgends registriert ist. Im laufenden Backend fiel das nie auf, weil
# `api/tickets.py` die Modelle mitzieht.
from app.models.ticket import (
    Ticket,
    TicketKind,
    TicketLevel,
    TicketPriority,
    TicketStatus,
)
from app.models.ticket_comment import TicketComment

__all__ = [
    "Base",
    "User",
    "Organization",
    "OrgMembership",
    "Server",
    "UsageRecord",
    "OrgTemplate",
    "TemplateFile",
    "ActivityLog",
    "Backup",
    "Schedule",
    "OrgInvite",
    "BillingSettings",
    "OrgBillingSettings",
    "Invoice",
    "InvoiceLine",
    "Notification",
    "OrgRole",
    "OrgRolePermission",
    "OrgRoleAudit",
    "OrgRoleKind",
    "RunnerFile",
    "RunnerEnv",
    "RunnerConfig",
    "OrgDiscordGuild",
    "OrgDiscordRoleMap",
    "LoginAttempt",
    "LoginLockout",
    "ApiKey",
    "ApiKeyOrg",
    "Region",
    "Node",
    "OrgRegion",
    "MigrationLeftover",
    "Ticket",
    "TicketComment",
    "TicketKind",
    "TicketLevel",
    "TicketPriority",
    "TicketStatus",
]
