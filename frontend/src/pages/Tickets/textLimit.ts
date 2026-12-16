/**
 * Byte-Grenze der TEXT-Spalten, gespiegelt aus `backend/app/schemas/ticket.py`.
 *
 * Gemessen wird in **Bytes, nicht Zeichen** — genau wie im Backend. MySQL-TEXT
 * fasst 65 535 Bytes, ein Emoji belegt in utf8mb4 vier davon. Ein Zähler auf
 * Zeichenbasis würde kurz vor der Grenze das Gegenteil von hilfreich sein.
 *
 * Der Zähler erscheint bewusst erst kurz vor dem Limit: bei einem Feld, das
 * 65 535 Bytes fasst, wäre ein dauerhaftes „312 / 65535" nur Rauschen.
 */

export const TEXT_MAX_BYTES = 65_535;

/** Ab diesem Anteil der Grenze wird der Zähler eingeblendet. */
const HINT_THRESHOLD = 0.9;

const encoder = new TextEncoder();

export function byteLength(text: string): number {
  return encoder.encode(text).length;
}

export interface TextLimitState {
  /** Zähler anzeigen? */
  show: boolean;
  /** Verbrauchte Bytes. */
  used: number;
  /** Grenze überschritten — das Backend würde mit 422 ablehnen. */
  over: boolean;
}

export function textLimitState(text: string): TextLimitState {
  const used = byteLength(text);
  return {
    show: used >= TEXT_MAX_BYTES * HINT_THRESHOLD,
    used,
    over: used > TEXT_MAX_BYTES,
  };
}
