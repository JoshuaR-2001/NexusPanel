import type { Server } from '../types';

type Status = Server['status'];

/** Eine Tabelle für alle Ansichten: Beschriftung, Farbe (CSS-Variable) und Klasse der Statusleiste (`.bar.*`). */
export const SERVER_STATUS: Record<Status, { label: string; color: string; bar: string }> = {
  running: { label: 'Läuft', color: 'var(--ok)', bar: 'ok' },
  starting: { label: 'Startet…', color: 'var(--warn)', bar: 'warn' },
  restarting: { label: 'Startet neu…', color: 'var(--warn)', bar: 'warn' },
  stopping: { label: 'Stoppt…', color: 'var(--warn)', bar: 'warn' },
  stopped: { label: 'Gestoppt', color: 'var(--off)', bar: 'off' },
  error: { label: 'Fehler', color: 'var(--err)', bar: 'err' },
  creating: { label: 'Wird erstellt', color: 'var(--info)', bar: 'info' },
  migrating: { label: 'Zieht um', color: 'var(--info)', bar: 'info' },
  // Node offline: letzter Stand unbekannt, keine Aktionen (serverActions bietet nichts an).
  unreachable: { label: 'Nicht erreichbar', color: 'var(--err)', bar: 'err' },
};

/** Unbekannter Wert (neueres Backend): Rohwert zeigen statt abzustürzen. */
export function statusInfo(status: string) {
  return SERVER_STATUS[status as Status] ?? { label: status, color: 'var(--txt)', bar: 'off' };
}

/** Container läuft — auch wenn der Server noch hochfährt (Logs, Werte). */
export function isUp(status: string): boolean {
  return status === 'running' || status === 'starting';
}

/**
 * Welche Knöpfe gerade angeboten werden. Stoppt/startet neu: alles gesperrt, für jeden Betrachter,
 * weil der Zwischenzustand live an alle geht. Startet: nur Stoppen (ein hängender Start muss abbrechbar sein).
 */
export function serverActions(status: string) {
  return { start: status === 'stopped', restart: status === 'running', stop: isUp(status) };
}
