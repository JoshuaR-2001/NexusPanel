import { useCallback, useEffect, useRef, useState } from 'react';
import { FileText } from 'lucide-react';
import { api } from '../../../api/client';
import { useReconnectingWebSocket } from '../../../hooks/useReconnectingWebSocket';
import { appendCapped } from '../../../utils/terminal';

interface Props {
  orgId: string;
  serverId: string;
  containerId: string | null;
  /** Live-Strom nur bei laufendem Server. */
  running: boolean;
}

export default function LogsTab({ orgId, serverId, containerId, running }: Props) {
  const [logs, setLogs] = useState('');
  const termRef = useRef<HTMLDivElement>(null);

  const handleMessage = useCallback((e: MessageEvent) => {
    const data = typeof e.data === 'string' ? e.data : String(e.data);
    if (!data) return;
    setLogs((prev) => appendCapped(prev, data));
    requestAnimationFrame(() => {
      if (termRef.current) termRef.current.scrollTop = termRef.current.scrollHeight;
    });
  }, []);

  // Bei gestopptem Container endet der Log-Strom sofort: Der Client verband sich
  // im Sekundentakt neu und hängte jedes Mal dieselben 100 Zeilen an. Dann nur
  // den letzten Stand einmal per REST laden.
  // (Der Tab wird bei Start/Stopp neu aufgebaut — siehe key in ServerDetail.)
  useEffect(() => {
    if (running || !containerId) return;
    api.get<{ logs: string }>(`/api/orgs/${orgId}/servers/${serverId}/logs?tail=500`)
      .then((r) => setLogs(r.logs || ''))
      .catch(() => { /* Toast vom API-Client */ });
  }, [running, containerId, orgId, serverId]);

  const path = containerId && running ? `/ws/logs/${containerId}` : null;
  // Jede (Wieder-)Verbindung schickt die letzten 100 Zeilen erneut — vorher leeren, sonst doppelt.
  const clearLogs = useCallback(() => setLogs(''), []);
  const { connected, givenUp } = useReconnectingWebSocket({
    path,
    onMessage: handleMessage,
    onOpen: clearLogs,
  });

  if (!containerId) {
    return (
      <div className="empty-state">
        <FileText size={40} strokeWidth={1.2} />
        <h3>Kein Container</h3>
        <p>Der Server hat noch keinen zugewiesenen Container.</p>
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <span style={{ fontSize: 12, color: connected ? 'var(--ok)' : 'var(--txt)' }}>
          ● {!running ? 'Server gestoppt — letzter Stand' : connected ? 'Live' : givenUp ? 'Verbindung fehlgeschlagen — Seite neu laden' : 'Verbinde…'}
        </span>
        <span style={{ fontSize: 12, color: 'var(--txt)' }}>
          {logs.split('\n').length} Zeilen
        </span>
      </div>
      <div className="terminal" ref={termRef}>
        {logs || 'Warte auf Logs...'}
      </div>
    </div>
  );
}
