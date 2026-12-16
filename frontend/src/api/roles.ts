/* API-Client für Custom Roles */

import { api } from './client';
import type { OrgRole, RoleTemplate, AvailablePermission } from '../types';

/**
 * Alle Rollen einer Organisation abrufen
 */
export async function getRoles(orgId: number): Promise<OrgRole[]> {
  return api.get<OrgRole[]>(`/api/orgs/${orgId}/roles`);
}

/**
 * Einzelne Rolle abrufen
 */
export async function getRole(orgId: number, roleId: number): Promise<OrgRole> {
  return api.get<OrgRole>(`/api/orgs/${orgId}/roles/${roleId}`);
}

/**
 * Neue Rolle erstellen
 */
export async function createRole(
  orgId: number,
  data: {
    name: string;
    description?: string;
    color?: string;
    permissions: string[];
  }
): Promise<OrgRole> {
  return api.post<OrgRole>(`/api/orgs/${orgId}/roles`, data);
}

/**
 * Rolle aktualisieren
 */
export async function updateRole(
  orgId: number,
  roleId: number,
  data: {
    name?: string;
    description?: string;
    color?: string;
  }
): Promise<OrgRole> {
  return api.put<OrgRole>(`/api/orgs/${orgId}/roles/${roleId}`, data);
}

/**
 * Berechtigungen einer Rolle setzen
 */
export async function setRolePermissions(
  orgId: number,
  roleId: number,
  permissions: string[]
): Promise<OrgRole> {
  return api.put<OrgRole>(`/api/orgs/${orgId}/roles/${roleId}/permissions`, permissions);
}

/**
 * Rolle löschen
 */
export async function deleteRole(orgId: number, roleId: number): Promise<void> {
  return api.delete<void>(`/api/orgs/${orgId}/roles/${roleId}`);
}

/**
 * Rolle einem Mitglied zuweisen
 */
export async function assignRoleToMember(
  orgId: number,
  roleId: number,
  memberId: number
): Promise<{ id: number; user_id: number; org_id: number; role_id: number; is_owner: boolean }> {
  return api.post(`/api/orgs/${orgId}/roles/${roleId}/assign?member_id=${memberId}`, { role_id: roleId });
}

/**
 * Vordefinierte Rollen-Templates abrufen
 */
export async function getRoleTemplates(): Promise<RoleTemplate[]> {
  return api.get<RoleTemplate[]>('/api/orgs/roles/templates');
}

/**
 * Alle verfügbaren Berechtigungen abrufen
 */
export async function getAvailablePermissions(): Promise<{
  permissions: AvailablePermission[];
  categories: Record<string, string>;
}> {
  return api.get('/api/orgs/roles/permissions');
}
