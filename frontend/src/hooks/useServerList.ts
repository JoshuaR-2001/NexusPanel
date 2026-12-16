/** @license NexusPanel - Shared Server List Logic */

import { useState, useEffect, useCallback, useRef } from 'react';
import { api } from '../api/client';
import { useLiveTopic } from '../context/EventsContext';
import type { Server } from '../types';

// Laufende Abrufe je Org (und silent/laut): Seitenleiste und Seite benutzen den Hook gleichzeitig und
// laden beim Öffnen und bei jedem Ereignis im selben Moment — so geht nur eine Anfrage raus.
// Kein Zwischenspeicher: der Eintrag fällt weg, sobald die Antwort da ist.
const inflight = new Map<string, Promise<Server[]>>();
function loadServers(orgId: number, silent: boolean): Promise<Server[]> {
  const key = `${orgId}:${silent}`;
  let p = inflight.get(key);
  if (!p) {
    p = api.get<Server[]>(`/api/orgs/${orgId}/servers`, silent ? { silent } : undefined)
      .finally(() => inflight.delete(key));
    inflight.set(key, p);
  }
  return p;
}

/**
 * Hook: useServerList
 * Holt die Server-Liste einer Org, hält sie live aktuell und bietet Server-Aktionen an.
 * Benutzt von Dashboard, Serverliste und Seitenleiste.
 */
export function useServerList(orgId: number) {
  const [servers, setServers] = useState<Server[]>([]);
  const [loading, setLoading] = useState(true);
  // Letztes Laden fehlgeschlagen: Ansichten zeigen dann einen Fehler statt „Keine Server“.
  const [error, setError] = useState(false);

  const fetchServers = useCallback(async () => {
    if (!orgId) {
      setServers([]);
      setLoading(false);
      return;
    }

    setLoading(true);
    try {
      const data = await loadServers(orgId, false);
      setServers(Array.isArray(data) ? data : []);
      setError(false);
    } catch {
      // Eine evtl. noch vorhandene Liste gehört zur vorherigen Org — nicht weiter zeigen.
      setServers([]);
      setError(true);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  // Server, an denen gerade eine Aktion läuft (POST noch offen, bei Stopp mit Speichern bis 120 s).
  // Die Ref sperrt auch einen zweiten Klick, der vor dem nächsten Rendern kommt.
  const busyRef = useRef(new Set<number>());
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set());

  const serverAction = useCallback(async (serverId: number, action: 'start' | 'stop' | 'restart') => {
    if (busyRef.current.has(serverId)) return;
    busyRef.current.add(serverId);
    setBusy(new Set(busyRef.current));
    try {
      const updated = await api.post<Server>(`/api/orgs/${orgId}/servers/${serverId}/action`, { action });
      setServers((prev) => prev.map((s) => (s.id === serverId ? updated : s)));
    } catch {
      // Fehler werden von API-Client behandelt
    } finally {
      busyRef.current.delete(serverId);
      setBusy(new Set(busyRef.current));
    }
  }, [orgId]);

  // Leise nachladen (ohne Lade-Flackern), z. B. nach Ereignissen oder einer Übertragung.
  const refresh = useCallback(() => {
    if (!orgId) return;
    loadServers(orgId, true)
      .then((data) => {
        setServers(Array.isArray(data) ? data : []);
        setError(false);
      })
      // Alte Liste behalten, aber als veraltet kennzeichnen.
      .catch(() => setError(true));
  }, [orgId]);

  useEffect(() => {
    fetchServers();
  }, [fetchServers]);

  // Live: Statuswechsel sofort übernehmen; bei allem, was die Liste selbst
  // ändert (neu, gelöscht, umbenannt, neu erstellt) oder nach einer
  // Verbindungsunterbrechung leise neu laden — ohne Lade-Flackern.
  useLiveTopic(orgId ? `org:${orgId}` : null, (event) => {
    if (event.type === 'server.status') {
      const { server_id: id, status } = event.data as { server_id: number; status: Server['status'] };
      setServers((prev) => prev.map((s) => (s.id === id ? { ...s, status } : s)));
      return;
    }
    // Org-Abo entzogen (nicht mehr Mitglied): alte Liste nicht weiter zeigen.
    if (event.type === 'denied') {
      setServers([]);
      refresh();
      return;
    }
    if (['resync', 'server.created', 'server.deleted', 'server.updated'].includes(event.type)) {
      refresh();
      return;
    }
    if (event.type === 'server.migration') {
      const { server_id: id, step } = event.data as { server_id: number; step: string };
      if (step !== 'done' && step !== 'failed') {
        setServers((prev) => prev.map((s) => (s.id === id ? { ...s, status: 'migrating' } : s)));
      }
    }
  });

  // Stats berechnen
  const runningCount = servers.filter((s) => s.status === 'running').length;
  const totalCpu = servers.reduce((sum, s) => sum + s.cpu_limit, 0);
  const totalRam = servers.reduce((sum, s) => sum + s.ram_limit_mb, 0);

  return {
    servers,
    loading,
    error,
    serverAction,
    busy,
    refresh,
    stats: {
      runningCount,
      totalCpu,
      totalRam,
    },
  };
}
