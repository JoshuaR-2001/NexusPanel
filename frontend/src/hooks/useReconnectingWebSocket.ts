/**
 * WebSocket-Hook mit automatischem Reconnect (Exponential Backoff).
 *
 * Verbindet beim Mount, schliesst sauber beim Unmount oder Pfad-Wechsel.
 *
 * Wichtige Eigenschaft: Der Hook akzeptiert einen **Pfad** (z.B. `/ws/logs/<id>`)
 * statt einer fertigen URL. Token und Protokoll werden bei JEDEM Reconnect
 * frisch aus `localStorage` bzw. `window.location` aufgeloest. Damit wirkt
 * sich ein Token-Refresh automatisch auf den naechsten Reconnect aus —
 * vorher hing der WS mit einem widerrufenen Token in Endlosschleife.
 *
 * Reconnect-Backoff: 1s, 2s, 4s, 8s, 16s (cap 30s). Bei erfolgreichem Open
 * wird der Backoff auf 1s zurueckgesetzt. Der Hook gibt bei Netzfehlern NIE
 * endgueltig auf: Nach `maxAttempts` Fehlversuchen versucht er es weiter im
 * Abstand `maxBackoffMs` (ein Request alle 30 s ist kein Wakeup-Storm). Frueher
 * war nach ~2 Minuten Schluss — jeder Backend-Neustart, der laenger dauerte,
 * liess die Seite bis zum F5 ohne Live-Daten zurueck.
 *
 * Sofortiger neuer Versuch, wenn der Browser wieder online ist oder der Tab
 * wieder sichtbar wird (Laptop aufgeklappt, Tab aus dem Hintergrund geholt).
 *
 * Bei Auth-Verweigerung (Code 4001) wird EINMAL der Access-Token erneuert und
 * neu verbunden — ein abgelaufener Token ist der Normalfall bei lange offenen
 * Tabs. Erst wenn auch das scheitert (oder bei 4403), gilt `givenUp`.
 *
 * Optional `idleTimeoutMs`: Kommt so lange keine Nachricht, gilt die Verbindung
 * als tot (halb offene TCP-Verbindung nach Standby/Netzwechsel) und wird neu
 * aufgebaut. Nur sinnvoll fuer Kanaele mit Heartbeat (`/ws/events`). Auf solchen
 * Kanaelen prueft „wieder sichtbar/online" zusaetzlich, ob die letzte Nachricht
 * aelter als `STALE_ON_WAKE_MS` ist — nach Standby steht der Socket oft noch auf
 * „offen", obwohl er tot ist; dann wird sofort neu verbunden statt bis zu 75 s zu warten.
 */

import { useEffect, useRef, useState } from 'react';
import { tryRefresh } from '../api/client';

export interface UseReconnectingWebSocketOptions {
  /** Pfad inkl. fuehrendem Slash, z.B. "/ws/logs/<container-id>". `null` = nicht verbinden. */
  path: string | null;
  onMessage?: (event: MessageEvent) => void;
  /** Bei jedem (Wieder-)Verbinden, vor der ersten Nachricht — z. B. um einen Puffer zu leeren, den der Server neu füllt. */
  onOpen?: () => void;
  /** Liste von Close-Codes, bei denen NICHT reconnected werden soll. Default: [4001, 4403]. */
  noReconnectCodes?: number[];
  /** Maximaler Backoff in ms. Default 30000. */
  maxBackoffMs?: number;
  /** Anzahl Versuche mit wachsendem Abstand; danach geht es im Abstand `maxBackoffMs` weiter. Default 8. */
  maxAttempts?: number;
  /** Ohne Nachricht für diese Zeit gilt die Verbindung als tot. Default: aus. */
  idleTimeoutMs?: number;
}

export interface UseReconnectingWebSocketResult {
  connected: boolean;
  /** Wahr, wenn der Server die Verbindung endgültig verweigert (Anmeldung/Rechte). */
  givenUp: boolean;
  send: (data: string) => boolean;
}

const INITIAL_BACKOFF_MS = 1000;
/** Server pingt alle 30 s (`_PING_SECONDS`); länger still = Verbindung vermutlich tot. */
const STALE_ON_WAKE_MS = 35_000;

/**
 * Baut die WS-URL aus einem Pfad. Der Token wird NICHT mehr per Query
 * mitgegeben (K6) — Access-Logs, Referer, Browser-History würden ihn sonst
 * persistieren. Stattdessen:
 *   - Same-Origin-Cookie `nx_access` (K7) geht automatisch mit
 *   - Legacy-Fallback: Token als Sec-WebSocket-Protocol (siehe `wsProtocols`)
 */
export function buildWsUrl(path: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}${path}`;
}

/**
 * Liefert die Subprotocol-Liste für den WebSocket-Konstruktor. Wenn noch ein
 * Legacy-Token in localStorage steht (Übergangsphase K7), wird er als
 * `nexus.token.<jwt>` mit `nexus` als Bestätigungs-Subprotocol gesendet.
 * Sobald ausschließlich Cookies genutzt werden, gibt die Funktion `undefined`
 * zurück und der Cookie übernimmt die Auth.
 */
export function wsProtocols(): string[] | undefined {
  const legacyToken = localStorage.getItem('token');
  if (!legacyToken) return undefined;
  return [`nexus.token.${legacyToken}`, 'nexus'];
}

export function useReconnectingWebSocket({
  path,
  onMessage,
  onOpen,
  noReconnectCodes = [4001, 4403],
  maxBackoffMs = 30_000,
  maxAttempts = 8,
  idleTimeoutMs,
}: UseReconnectingWebSocketOptions): UseReconnectingWebSocketResult {
  const [connected, setConnected] = useState(false);
  const [givenUp, setGivenUp] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const onMessageRef = useRef(onMessage);
  const onOpenRef = useRef(onOpen);
  const cancelledRef = useRef(false);
  const reconnectTimerRef = useRef<number | null>(null);
  const backoffRef = useRef(INITIAL_BACKOFF_MS);
  const attemptsRef = useRef(0);

  // Aktuellen onMessage-Callback in Ref halten, ohne den Verbindungs-Effekt
  // bei jedem Re-Render zu triggern.
  useEffect(() => {
    onMessageRef.current = onMessage;
    onOpenRef.current = onOpen;
  }, [onMessage, onOpen]);

  useEffect(() => {
    if (!path) return;

    cancelledRef.current = false;
    backoffRef.current = INITIAL_BACKOFF_MS;
    attemptsRef.current = 0;
    setGivenUp(false);
    let refreshTried = false;   // 4001: genau ein Erneuerungsversuch je „Pechsträhne“
    let stopped = false;        // endgültig verweigert — kein weiterer Versuch
    let idleTimer: number | null = null;
    let lastMessageAt = 0;      // Zeitpunkt von open/letzter Nachricht, für die Prüfung beim Aufwachen

    const clearIdle = () => {
      if (idleTimer !== null) {
        window.clearTimeout(idleTimer);
        idleTimer = null;
      }
    };
    const armIdle = (ws: WebSocket) => {
      if (!idleTimeoutMs) return;
      lastMessageAt = Date.now();
      clearIdle();
      idleTimer = window.setTimeout(() => {
        // Schließen löst onclose aus — der kümmert sich um den Neuaufbau.
        if (wsRef.current === ws) ws.close(4000, 'idle-timeout');
      }, idleTimeoutMs);
    };

    const connect = () => {
      if (cancelledRef.current) return;
      // Nie zwei Verbindungen gleichzeitig (Timer und „wieder online“ können zusammenfallen).
      const existing = wsRef.current;
      if (existing && existing.readyState <= WebSocket.OPEN) return;

      // URL pro Versuch frisch bauen. Cookie und Subprotocol werden zur
      // Handshake-Zeit ausgewertet — ein Token-Refresh wirkt sich also
      // automatisch auf den nächsten Reconnect aus.
      const url = buildWsUrl(path);
      const protocols = wsProtocols();
      let ws: WebSocket;
      try {
        ws = protocols ? new WebSocket(url, protocols) : new WebSocket(url);
      } catch {
        // Konstruktor kann z.B. bei ungueltiger URL synchron werfen.
        scheduleReconnect();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        backoffRef.current = INITIAL_BACKOFF_MS;
        attemptsRef.current = 0;
        refreshTried = false;
        setGivenUp(false);
        setConnected(true);
        armIdle(ws);
        onOpenRef.current?.();
      };
      ws.onmessage = (e) => {
        armIdle(ws);
        onMessageRef.current?.(e);
      };
      ws.onerror = () => {
        // Onclose folgt direkt nach Error — Reconnect wird dort behandelt.
      };
      ws.onclose = (e) => {
        clearIdle();
        // Ein älterer Socket, der erst jetzt zugeht, darf den neuen nicht stören.
        if (wsRef.current !== ws) return;
        wsRef.current = null;
        setConnected(false);
        if (cancelledRef.current) return;
        if (e.code === 4001 && noReconnectCodes.includes(4001) && !refreshTried) {
          // Abgelaufener Access-Token: einmal erneuern, dann neu verbinden.
          refreshTried = true;
          tryRefresh()
            .then((ok) => {
              if (cancelledRef.current) return;
              if (ok) connect();
              else giveUp();
            })
            .catch(() => { if (!cancelledRef.current) giveUp(); });
          return;
        }
        if (noReconnectCodes.includes(e.code)) {
          giveUp();
          return;
        }
        scheduleReconnect();
      };
    };

    const giveUp = () => {
      stopped = true;
      setGivenUp(true);
    };

    const scheduleReconnect = () => {
      if (reconnectTimerRef.current !== null) return;
      attemptsRef.current += 1;
      // Nach `maxAttempts` nicht aufgeben, sondern im Höchstabstand weiterversuchen.
      const delay = attemptsRef.current > maxAttempts ? maxBackoffMs : Math.min(backoffRef.current, maxBackoffMs);
      backoffRef.current = Math.min(backoffRef.current * 2, maxBackoffMs);
      reconnectTimerRef.current = window.setTimeout(() => {
        reconnectTimerRef.current = null;
        connect();
      }, delay);
    };

    // Netz wieder da / Tab wieder sichtbar: nicht auf den Timer warten.
    const wake = () => {
      if (cancelledRef.current || stopped) return;
      if (document.visibilityState === 'hidden') return;
      const current = wsRef.current;
      if (current && current.readyState === WebSocket.OPEN && idleTimeoutMs
          && Date.now() - lastMessageAt > STALE_ON_WAKE_MS) {
        // Vermutlich tot (Standby/Netzwechsel): abkoppeln und sofort neu verbinden.
        // Sein spätes onclose läuft dann ins Leere (wsRef zeigt nicht mehr auf ihn).
        clearIdle();
        wsRef.current = null;
        current.close(4000, 'stale-on-wake');
        setConnected(false);
      } else if (current && current.readyState <= WebSocket.OPEN) return;
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      backoffRef.current = INITIAL_BACKOFF_MS;
      attemptsRef.current = 0;
      connect();
    };
    window.addEventListener('online', wake);
    document.addEventListener('visibilitychange', wake);

    connect();

    return () => {
      cancelledRef.current = true;
      clearIdle();
      window.removeEventListener('online', wake);
      document.removeEventListener('visibilitychange', wake);
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      const ws = wsRef.current;
      wsRef.current = null;
      if (ws && ws.readyState <= WebSocket.OPEN) {
        ws.close(1000, 'client-unmount');
      }
      setConnected(false);
    };
    // noReconnectCodes/maxBackoffMs/maxAttempts bewusst nicht in Deps —
    // Re-Connect bei Options-Aenderungen ist nicht gewollt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  const send = (data: string): boolean => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(data);
    return true;
  };

  return { connected, givenUp, send };
}
