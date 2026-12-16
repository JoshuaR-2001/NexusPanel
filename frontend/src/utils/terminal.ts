/** Höchstzahl Zeilen in Logs/Konsole — ohne Grenze wächst der Text bei laufendem Server ohne Ende. */
export const MAX_TERMINAL_LINES = 2000;

/** Hängt `chunk` an und behält nur die letzten `max` Zeilen. */
export function appendCapped(prev: string, chunk: string, max = MAX_TERMINAL_LINES): string {
  const text = prev + chunk;
  const lines = text.split('\n');
  return lines.length > max ? lines.slice(-max).join('\n') : text;
}
