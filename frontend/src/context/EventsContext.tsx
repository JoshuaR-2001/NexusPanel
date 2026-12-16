/**
 * Zentraler Ereigniskanal: EINE WebSocket-Verbindung für die gesamte App.
 *
 * Komponenten melden mit `useLiveTopic` Interesse an einem Topic an; die
 * Referenzzählung sorgt dafür, dass ein Topic erst beim letzten Abmelden
 * wieder abbestellt wird. Zwei offene Serverseiten erzeugen also ein Abo,
 * nicht zwei.
 *
 * Nach jedem Reconnect und bei einem `resync` vom Server bekommen alle
 * Verbraucher ein `resync`-Ereignis und laden einmal per REST nach — während
 * einer Trennung verpasste Ereignisse sind sonst verloren.
 *
 * Lehnt der Server ein Abo ab (`denied`), bekommen nur die Handler dieses
 * Topics ein `denied`-Ereignis.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useReconnectingWebSocket } from '../hooks/useReconnectingWebSocket';

export interface LiveEvent {
  topic: string;
  type: string;
  at: string;
  data: Record<string, unknown>;
}

type Handler = (event: LiveEvent) => void;

interface EventsContextValue {
  addHandler: (topic: string, handler: Handler) => () => void;
}

/**
 * Bewusst ZWEI Kontexte: `EventsCtx` bleibt über die gesamte Lebensdauer
 * unverändert, `ConnectionCtx` wechselt bei jedem Verbindungswechsel. Lägen
 * beide zusammen, würde jeder Reconnect alle Verbraucher-Effekte neu auslösen
 * — jedes Topic würde ab- und sofort wieder angemeldet.
 */
const EventsCtx = createContext<EventsContextValue | null>(null);
const ConnectionCtx = createContext<{ connected: boolean; givenUp: boolean }>({
  connected: false,
  givenUp: false,
});

/** Ereignis, das Verbraucher zum Nachladen per REST auffordert. */
const RESYNC: LiveEvent = { topic: '', type: 'resync', at: '', data: {} };

export function EventsProvider({ children }: { children: ReactNode }) {
  // topic -> Menge der Handler. Ref, weil Änderungen keinen Rerender brauchen.
  const handlers = useRef(new Map<string, Set<Handler>>());
  const sendRef = useRef<((data: string) => boolean) | null>(null);
  // Spiegelt `connected` für die stabile `addHandler`-Funktion. Solange die
  // Verbindung noch nicht steht, meldet niemand einzeln an — das erledigt die
  // Sammelanmeldung beim Verbinden, sonst ginge jedes Abo doppelt raus.
  const connectedRef = useRef(false);
  const [connected, setConnected] = useState(false);

  const notifyAll = useCallback((event: LiveEvent) => {
    handlers.current.forEach((set) => set.forEach((handler) => handler(event)));
  }, []);

  const onMessage = useCallback(
    (event: MessageEvent) => {
      let payload: LiveEvent;
      try {
        payload = JSON.parse(event.data as string) as LiveEvent;
      } catch {
        return;
      }

      // Der Server hat Ereignisse verworfen — alle Ansichten neu laden.
      if (payload.type === 'resync') {
        notifyAll(RESYNC);
        return;
      }
      // Steuernachrichten ohne Nutzlast: Heartbeat und Abo-Quittungen.
      if (payload.type === 'ping' || payload.type === 'subscribed') {
        return;
      }
      // Abo abgelehnt oder entzogen (Recht weg, Server übertragen): ab jetzt
      // kommt nichts mehr — die Ansicht muss selbst nachladen bzw. gehen.
      if (payload.type === 'denied') {
        const denied: LiveEvent = { topic: payload.topic, type: 'denied', at: '', data: {} };
        handlers.current.get(payload.topic)?.forEach((handler) => handler(denied));
        return;
      }

      handlers.current.get(payload.topic)?.forEach((handler) => handler(payload));
    },
    [notifyAll],
  );

  // Der Server schickt alle 30 s ein Ping. 75 s Stille = Verbindung tot
  // (Standby, Netzwechsel) → neu aufbauen; danach folgt automatisch `resync`.
  const ws = useReconnectingWebSocket({ path: '/ws/events', onMessage, idleTimeoutMs: 75_000 });
  sendRef.current = ws.send;

  // Reconnect: alle Topics neu anmelden und Verbraucher nachladen lassen.
  useEffect(() => {
    if (!ws.connected) {
      connectedRef.current = false;
      setConnected(false);
      return;
    }
    connectedRef.current = true;
    setConnected(true);

    const topics = Array.from(handlers.current.keys());
    if (topics.length > 0) {
      ws.send(JSON.stringify({ action: 'subscribe', topics }));
    }
    notifyAll(RESYNC);
    // ws.send ist über die Lebensdauer stabil; nur der Verbindungswechsel zählt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ws.connected]);

  const addHandler = useCallback((topic: string, handler: Handler) => {
    let set = handlers.current.get(topic);
    const isNewTopic = set === undefined;
    if (set === undefined) {
      set = new Set();
      handlers.current.set(topic, set);
    }
    set.add(handler);
    if (isNewTopic && connectedRef.current) {
      sendRef.current?.(JSON.stringify({ action: 'subscribe', topics: [topic] }));
    }

    return () => {
      const current = handlers.current.get(topic);
      if (current === undefined) return;
      current.delete(handler);
      if (current.size === 0) {
        handlers.current.delete(topic);
        sendRef.current?.(JSON.stringify({ action: 'unsubscribe', topics: [topic] }));
      }
    };
  }, []);

  const channel = useMemo(() => ({ addHandler }), [addHandler]);
  const connection = useMemo(
    () => ({ connected, givenUp: ws.givenUp }),
    [connected, ws.givenUp],
  );

  return (
    <EventsCtx.Provider value={channel}>
      <ConnectionCtx.Provider value={connection}>{children}</ConnectionCtx.Provider>
    </EventsCtx.Provider>
  );
}

/**
 * Meldet Interesse an einem Topic an. `null` = nichts abonnieren (z. B.
 * solange die ID noch nicht feststeht).
 */
export function useLiveTopic(topic: string | null, handler: Handler): void {
  const ctx = useContext(EventsCtx);
  const handlerRef = useRef(handler);
  handlerRef.current = handler;

  useEffect(() => {
    if (ctx === null || topic === null) return;
    return ctx.addHandler(topic, (event) => handlerRef.current(event));
  }, [ctx, topic]);
}

/** Verbindungszustand — für den Hinweis „Live-Verbindung getrennt". */
export function useLiveConnection(): { connected: boolean; givenUp: boolean } {
  return useContext(ConnectionCtx);
}
