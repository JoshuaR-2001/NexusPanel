/* Globale TypeScript-Typen für NexusPanel */

export interface User {
  id: number;
  username: string;
  email: string;
  global_role: string;
  is_active: boolean;
  created_at: string;
}

export interface Organization {
  id: number;
  name: string;
  slug: string;
  max_cpu_cores: number;
  max_ram_mb: number;
  max_containers: number;
  max_backup_gb_per_container: number;
  // Steuert, ob der Billing-Bereich für diese Org sichtbar ist (Sidebar +
  // Route /billing) und ob der Billing-Tab im Super-Admin-Org-Detail erscheint.
  // Nur Super-Admin/Super-Mod darf das ändern.
  billing_enabled: boolean;
  billing_id: string | null;
  created_at: string;
}

export interface Server {
  id: number;
  org_id: number;
  name: string;
  template_name: string;
  container_id: string | null;
  status: 'running' | 'stopped' | 'error' | 'creating' | 'migrating' | 'starting' | 'stopping' | 'restarting' | 'unreachable';
  cpu_limit: number;
  ram_limit_mb: number;
  port_mappings: string | null;
  domain: string | null;
  game_config: string | null;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

// Template-Builder (ADR 0002, Phase 1)
// Tab-Definition aus dem Template — vom Frontend interpretiert.
// Built-in-Typen werden auf existierende Tab-Komponenten gemappt
// (siehe ServerDetail.tsx). Daten-Typen (player-list, http-table, …)
// kommen mit Phase 3.
export type TemplateTabType =
  | 'builtin:overview'
  | 'builtin:stats'
  | 'builtin:console'
  | 'builtin:logs'
  | 'builtin:files'
  | 'builtin:backups'
  | 'builtin:schedules'
  | 'builtin:config'
  | 'builtin:se-mods'
  | 'builtin:mc-mods'
  | 'builtin:mc-modpacks'
  | 'builtin:players'
  | 'builtin:code'
  | 'builtin:env'
  | 'builtin:runner-config'
  // Daten-Tab-Typen (Phase 3 — heute noch ohne Renderer)
  | 'player-list'
  | 'rcon-actions'
  | 'http-table'
  | 'http-stats-grid'
  | 'iframe'
  | 'markdown'
  | 'form-action'
  | 'file-view'
  | 'mod-manager';

export interface TemplateTab {
  key: string;
  label: string;
  type: TemplateTabType;
  config?: Record<string, unknown>;
  enabled?: boolean;
}

export interface TemplateConfigField {
  key: string;
  label: string;
  type: 'text' | 'number' | 'select';
  default?: string | number;
  options?: string[];
  group?: string;
}

export interface Template {
  id: number | null;
  slug: string;
  name: string;
  description: string;
  category: string | null;
  icon: string | null;
  visibility: 'system' | 'private' | 'public';
  beta: boolean;
  image: string;
  image_source: 'registry' | 'dockerfile' | 'tag';
  // `udp` fehlte hier, wird von den Templates aber verwendet (space_engineers,
  // satisfactory, palworld, …) — siehe backend/app/templates/*.yaml.
  routing: 'tcp' | 'udp' | 'http';
  default_port: number | null;
  ports: Array<{ container: number; protocol?: string; description?: string }>;
  environment: Record<string, string>;
  config_fields: TemplateConfigField[];
  volumes: Array<{ container: string; description?: string }>;
  files_root: string | null;
  command_template: string | null;
  run_mode: string | null;
  tabs: TemplateTab[];
  actions: Array<Record<string, unknown>>;
  rcon: { port?: number; password_env?: string; list_command?: string; parse_regex?: string } | null;
  player_list: Record<string, unknown>;
  console: Record<string, unknown>;
  mods: Record<string, unknown>;
  mods_enabled: boolean;
  version: number;
  scope: 'global' | 'org' | 'marketplace';
  org_id: number | null;
}

// Eintrag der Vorlagenlisten (`GET /api/templates`, `/api/orgs/{id}/templates`):
// nur die Kartenfelder, Einzelheiten über den Einzelabruf.
export type TemplateCard = Pick<
  Template,
  'id' | 'slug' | 'name' | 'description' | 'category' | 'icon' | 'visibility'
  | 'beta' | 'image' | 'routing' | 'version' | 'scope' | 'org_id'
> & { tab_count: number };

export interface ErrorResponse {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown>;
  };
}

// Custom Roles Typen
export interface OrgRole {
  id: number;
  org_id: number;
  name: string;
  description: string | null;
  is_custom: boolean;
  color: string | null;
  created_at: string;
  permissions: RolePermission[];
  member_count: number;
  // Liefert das Backend seit dem Rollen-Refactor mit (_serialize_role in
  // api/roles.py); im Typ bisher nur nicht deklariert. Das Discord-Mapping
  // braucht beides: `slug` um die Owner-Rolle auszuschließen, `rank` für die
  // Anzeige der Hierarchie.
  slug?: string;
  rank?: number;
  kind?: string;
  is_system?: boolean;
}

// ----- Discord-Anbindung -----

export interface DiscordRole {
  id: string;
  name: string;
  color: number;
  position: number;
  managed: boolean;
}

export interface DiscordRoleMapping {
  id: number;
  discord_role_id: string;
  discord_role_name: string | null;
  org_role_id: number;
  org_role_name: string | null;
  org_role_color: string | null;
  org_role_rank: number | null;
}

export interface DiscordGuildLink {
  id: number;
  guild_id: string;
  guild_name: string | null;
  guild_icon_url: string | null;
  sync_enabled: boolean;
  last_sync_at: string | null;
  last_sync_error: string | null;
  mappings: DiscordRoleMapping[];
}

export interface RolePermission {
  permission: string;
}

export interface RoleTemplate {
  name: string;
  description: string;
  permissions: string[];
  color: string | null;
}

export interface Member {
  id: number;
  user_id: number;
  org_id: number;
  role: string | null;
  role_id: number | null;
  is_owner: boolean;
  joined_at: string;
  username?: string;
  email?: string;
}

export interface AvailablePermission {
  id: string;
  label: string;
}

// Ticket-System Typen
export const TicketStatus = {
  OPEN: 'open',
  IN_PROGRESS: 'in_progress',
  RESOLVED: 'resolved',
  CLOSED: 'closed',
} as const;

export const TicketPriority = {
  LOW: 'low',
  MEDIUM: 'medium',
  HIGH: 'high',
  CRITICAL: 'critical',
} as const;

export const TicketKind = {
  BUG: 'bug',
  FEATURE_REQUEST: 'feature_request',
  QUESTION: 'question',
} as const;

export type TicketStatus = typeof TicketStatus[keyof typeof TicketStatus];
export type TicketPriority = typeof TicketPriority[keyof typeof TicketPriority];
export type TicketKind = typeof TicketKind[keyof typeof TicketKind];

export type TicketLevel = 'org' | 'super_admin';

export interface Ticket {
  id: number;
  user_id: number | null;
  org_id: number | null;
  title: string;
  description: string;
  correlation_id: string | null;
  page_url: string | null;
  browser_info: string | null;
  status: TicketStatus;
  priority: TicketPriority;
  kind: TicketKind;
  level: TicketLevel;
  logs_json: string | null;
  admin_comment: string | null;
  resolved_by: number | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

/** Ticket aus `GET /api/tickets` — ohne Log-Anhang, den liefert nur die Einzelansicht. */
export type TicketListItem = Omit<Ticket, 'logs_json'>;

export interface TicketComment {
  id: number;
  ticket_id: number;
  user_id: number;
  content: string;
  is_admin: boolean;
  created_at: string;
  username: string | null;
}

/** Region, die eine Organisation nutzen darf (GET /api/orgs/{id}/regions). */
export interface OrgRegion {
  id: number;
  slug: string;
  name: string;
  description: string | null;
  is_default: boolean;
  /** Mindestens ein Node der Region ist erreichbar. */
  available: boolean;
  /** Region des Masters — nur dort laufen Python-Runner. */
  is_master: boolean;
}
