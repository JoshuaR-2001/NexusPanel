import { useCallback, useRef, useState } from 'react';
import { Send, Terminal } from 'lucide-react';
import { useReconnectingWebSocket } from '../../../hooks/useReconnectingWebSocket';
import { appendCapped } from '../../../utils/terminal';

interface Props {
  serverId: string;
  containerId: string | null;
  /** Nur bei laufendem Container verbinden; sonst bleibt die letzte Ausgabe stehen. */
  running: boolean;
}

export default function ConsoleTab({ containerId, running }: Props) {
  const [output, setOutput] = useState('');
  const [input, setInput] = useState('');
  const termRef = useRef<HTMLDivElement>(null);

  const handleMessage = useCallback((e: MessageEvent) => {
    // Output wird via JSX-Text-Child gerendert ({output}) — React escaped
    // automatisch. Manuelles HTML-Escaping würde hier zu doppelt
    // escapten Entities ("&amp;") in der Anzeige führen.
    const data = typeof e.data === 'string' ? e.data : String(e.data);
    setOutput((prev) => appendCapped(prev, data));
    requestAnimationFrame(() => {
      if (termRef.current) termRef.current.scrollTop = termRef.current.scrollHeight;
    });
  }, []);

  // Gestoppt: nicht verbinden — der Log-Strom endet, die Konsole stünde sonst weiter auf „Verbunden“.
  // Beim Wiederstart verbindet sie neu; jede Verbindung schickt die letzten 80 Zeilen erneut, daher vorher leeren.
  const path = containerId && running ? `/ws/console/${containerId}` : null;
  const clearOutput = useCallback(() => setOutput(''), []);
  const { connected, givenUp, send } = useReconnectingWebSocket({
    path,
    onMessage: handleMessage,
    onOpen: clearOutput,
  });

  function sendCommand() {
    if (!input.trim()) return;
    if (send(input + '\n')) setInput('');
  }

  if (!containerId) {
    return (
      <div className="empty-state">
        <Terminal size={40} strokeWidth={1.2} />
        <h3>Kein Container</h3>
        <p>Der Server hat noch keinen zugewiesenen Container.</p>
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <span style={{ fontSize: 12, color: connected ? 'var(--ok)' : 'var(--txt)' }}>
          ● {!running ? 'Server gestoppt' : connected ? 'Verbunden' : givenUp ? 'Verbindung fehlgeschlagen — Seite neu laden' : 'Verbinde…'}
        </span>
      </div>
      <div className="terminal" ref={termRef}>
        {output || 'Warte auf Ausgabe...'}
      </div>
      <div className="console-input">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && sendCommand()}
          placeholder="Befehl eingeben..."
        />
        <button className="btn btn-primary btn-sm" onClick={sendCommand} disabled={!connected}>
          <Send size={14} />
        </button>
      </div>
    </div>
  );
}
