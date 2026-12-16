import { createContext, useContext, useEffect, useState } from 'react';
import { api, showToast, ApiError } from '../api/client';
import type { Organization } from '../types';

interface OrgContextValue {
  orgs: Organization[];
  currentOrg: Organization | null;
  setCurrentOrgId: (id: number) => void;
  reload: () => void;
}

const OrgContext = createContext<OrgContextValue>({
  orgs: [],
  currentOrg: null,
  setCurrentOrgId: () => {},
  reload: () => {},
});

export function OrgProvider({ children }: { children: React.ReactNode }) {
  const [orgs, setOrgs] = useState<Organization[]>([]);
  const [currentOrgId, setCurrentOrgId] = useState<number | null>(null);

  async function loadOrgs() {
    try {
      const data = await api.get<Organization[]>('/api/orgs');
      const orgsData = Array.isArray(data) ? data : [];
      setOrgs(orgsData);
      // Gespeicherte Org wiederherstellen oder erste wählen
      const saved = localStorage.getItem('currentOrgId');
      const savedId = saved ? Number(saved) : null;
      if (savedId && orgsData.some((o: Organization) => o.id === savedId)) {
        setCurrentOrgId(savedId);
      } else if (orgsData.length > 0) {
        setCurrentOrgId(orgsData[0].id);
      }
    } catch (err) {
      console.error('[OrgContext] Failed to load orgs:', err);
      // ApiError trägt bereits einen Toast (oder Redirect bei 401) aus dem
      // api-Client. Nur Netzwerk-/sonstige Fehler hier explizit melden,
      // damit der User nicht stumm vor leerer Org-Liste sitzt.
      if (!(err instanceof ApiError)) {
        const msg = err instanceof Error ? err.message : 'Unbekannter Fehler';
        showToast(`Organisationen konnten nicht geladen werden: ${msg}`, 'error');
      }
    }
  }

  useEffect(() => {
    loadOrgs();
  }, []);

  function switchOrg(id: number) {
    setCurrentOrgId(id);
    localStorage.setItem('currentOrgId', String(id));
  }

  const currentOrg = orgs.find((o) => o.id === currentOrgId) ?? null;

  return (
    <OrgContext.Provider value={{ orgs, currentOrg, setCurrentOrgId: switchOrg, reload: loadOrgs }}>
      {children}
    </OrgContext.Provider>
  );
}

export function useOrg() {
  return useContext(OrgContext);
}
