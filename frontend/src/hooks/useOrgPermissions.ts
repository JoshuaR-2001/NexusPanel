/* Hook für Org-Permissions (neues Rollensystem, April 2026).
 *
 * Lädt vom Backend das effektive Permission-Set für die aktuelle Org und
 * stellt eine has(perm)-Funktion zur Verfügung. UI-Gating sollte nur über
 * diesen Hook laufen, nicht über JWT-Claims oder Rollennamen.
 */

import { useEffect, useState, useCallback } from 'react';
import { api } from '../api/client';

export interface OrgPermissions {
  permissions: string[];      // ["*"] für Owner/Super-Admin, sonst Liste konkreter Permissions
  is_super_admin: boolean;
  is_owner: boolean;
  role_slug: string | null;
  role_id: number | null;
  role_rank: number;
  impersonating: boolean;
  legacy_role: string | null; // Compat-Feld für Altcode
}

const EMPTY: OrgPermissions = {
  permissions: [],
  is_super_admin: false,
  is_owner: false,
  role_slug: null,
  role_id: null,
  role_rank: 0,
  impersonating: false,
  legacy_role: null,
};

export function useOrgPermissions(orgId: number | null | undefined) {
  const [perms, setPerms] = useState<OrgPermissions>(EMPTY);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    if (!orgId) {
      setPerms(EMPTY);
      return;
    }
    setLoading(true);
    try {
      const data = await api.get<OrgPermissions>(`/api/orgs/${orgId}/me/permissions`, { silent: true });
      setPerms(data);
    } catch {
      setPerms(EMPTY);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => { refresh(); }, [refresh]);

  const has = useCallback((perm: string): boolean => {
    if (!perms.permissions || perms.permissions.length === 0) return false;
    if (perms.permissions.includes('*')) return true;
    return perms.permissions.includes(perm);
  }, [perms]);

  const hasAny = useCallback((list: string[]): boolean => list.some(has), [has]);

  return { perms, has, hasAny, loading, refresh };
}
