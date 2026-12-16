import {
  LayoutDashboard,
  Server,
  FileCode2,
  Ticket,
  Users,
  Settings,
  Building2,
  HeartPulse,
  ShieldAlert,
  Archive,
  CalendarClock,
  Receipt,
  Network,
  Globe,
  type LucideIcon,
} from 'lucide-react';

/** Was die Kontextspalte im jeweiligen Bereich zeigt. */
export type CtxKind =
  | 'none'
  | 'servers'
  | 'templates'
  | 'tickets'
  | 'users'
  | 'settings'
  | 'orgs'
  | 'admin';

export interface Area {
  id: string;
  label: string;
  icon: LucideIcon;
  to: string;
  ctx: CtxKind;
}

/**
 * Org-Ebene. Sechs Bereiche (Spec §4.1).
 * Aktivitäten sitzen als Reiter in der Übersicht, Rollen und Billing als
 * Unterseiten unter Einstellungen, Profil im Benutzer-Menü der Rail.
 */
export const ORG_AREAS: Area[] = [
  { id: 'uebersicht', label: 'Übersicht', icon: LayoutDashboard, to: '/', ctx: 'none' },
  { id: 'server', label: 'Server', icon: Server, to: '/servers', ctx: 'servers' },
  { id: 'templates', label: 'Templates', icon: FileCode2, to: '/templates', ctx: 'templates' },
  { id: 'tickets', label: 'Tickets', icon: Ticket, to: '/tickets', ctx: 'tickets' },
  { id: 'benutzer', label: 'Benutzer', icon: Users, to: '/users', ctx: 'users' },
  { id: 'einstellungen', label: 'Einstellungen', icon: Settings, to: '/settings', ctx: 'settings' },
];

/**
 * Betreiber-Ebene. Neun Bereiche statt der sechs aus dem Entwurf — Übersicht,
 * Benutzer und Tickets existieren live und fehlten in der Spec (dort in
 * Abschnitt 10 nachgetragen).
 */
export const OPERATOR_AREAS: Area[] = [
  { id: 'op-uebersicht', label: 'Übersicht', icon: LayoutDashboard, to: '/admin/dashboard', ctx: 'none' },
  { id: 'op-orgs', label: 'Organisationen', icon: Building2, to: '/admin/orgs', ctx: 'orgs' },
  { id: 'op-users', label: 'Benutzer', icon: Users, to: '/admin/users', ctx: 'admin' },
  { id: 'op-tickets', label: 'Tickets', icon: Ticket, to: '/admin/tickets', ctx: 'admin' },
  { id: 'op-nodes', label: 'Regionen & Nodes', icon: Globe, to: '/admin/nodes', ctx: 'admin' },
  { id: 'op-health', label: 'Health', icon: HeartPulse, to: '/admin/health', ctx: 'admin' },
  { id: 'op-security', label: 'Sicherheit', icon: ShieldAlert, to: '/admin/security', ctx: 'admin' },
  { id: 'op-backups', label: 'Backups', icon: Archive, to: '/admin/backups', ctx: 'admin' },
  { id: 'op-schedules', label: 'Zeitpläne', icon: CalendarClock, to: '/admin/schedules', ctx: 'admin' },
  { id: 'op-billing', label: 'System-Billing', icon: Receipt, to: '/admin/system/billing', ctx: 'admin' },
  { id: 'op-graph', label: 'Graph', icon: Network, to: '/admin/graph', ctx: 'admin' },
];

/** Unterseiten der Einstellungen. `billing` wird pro Org gefiltert. */
export const SETTINGS_PAGES = [
  { id: 'allgemein', label: 'Allgemein', to: '/settings' },
  { id: 'rollen', label: 'Rollen', to: '/roles' },
  { id: 'billing', label: 'Billing', to: '/billing' },
] as const;
