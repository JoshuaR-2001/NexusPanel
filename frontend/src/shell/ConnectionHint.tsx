import { useEffect, useState } from 'react';
import { WifiOff } from 'lucide-react';
import { useLiveConnection } from '../context/EventsContext';

/** Kurze Aussetzer (Reconnect nach Sekundenbruchteilen) sollen nicht blinken. */
export const HINT_DELAY_MS = 3000;

/**
 * Hinweis über dem Inhalt, solange die Live-Verbindung fehlt — sonst zeigt die
 * Seite bei Backend-Neustart oder Netzausfall alte Daten ohne jeden Hinweis.
 * Das Nachladen nach dem Reconnect erledigt EventsContext (`resync`).
 */
export default function ConnectionHint() {
  const { connected, givenUp } = useLiveConnection();
  const [late, setLate] = useState(false);

  useEffect(() => {
    if (connected) return;
    const timer = setTimeout(() => setLate(true), HINT_DELAY_MS);
    // Beim Wiederverbinden zurücksetzen, damit der nächste Aussetzer wieder wartet.
    return () => {
      clearTimeout(timer);
      setLate(false);
    };
  }, [connected]);

  if (connected || (!late && !givenUp)) return null;

  return (
    <div className="conn-hint" role="status">
      <WifiOff size={14} aria-hidden="true" />
      {givenUp ? (
        <>
          Live-Verbindung getrennt.
          <button type="button" className="conn-hint__btn" onClick={() => window.location.reload()}>
            Seite neu laden
          </button>
        </>
      ) : (
        'Live-Verbindung unterbrochen — verbinde neu…'
      )}
    </div>
  );
}
