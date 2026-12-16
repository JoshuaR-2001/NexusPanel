import { useCallback, useEffect, useRef, useState } from 'react';

export type ActionPhase = 'idle' | 'running' | 'success' | 'error';

interface Options {
  /** Rückfallzeit in den Ruhezustand. Spec §6.2: 1,8 s. */
  resetAfterMs?: number;
}

/**
 * Regel 1 des Bewegungssystems: jede Aktion bestätigt sich binnen 100 ms
 * sichtbar. Der Hook hält die Phase, sperrt gegen Doppelklick und fällt
 * nach Erfolg selbsttätig in den Ruhezustand zurück.
 *
 * Bewusst KEINE künstliche Mindestlaufzeit: ein Aufruf, der in 40 ms
 * antwortet, soll auch in 40 ms fertig sein. Sichtbar ist er trotzdem,
 * weil die Erfolgsphase ihre eigene Standzeit hat.
 */
export function useAction<T>(fn: () => Promise<T>, opts: Options = {}) {
  const { resetAfterMs = 1800 } = opts;
  const [phase, setPhase] = useState<ActionPhase>('idle');
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const alive = useRef(true);

  // Die Aktion selbst darf nicht in den Dependencies von `run` hängen —
  // Aufrufer übergeben meist eine inline erzeugte Funktion, die sich bei
  // jedem Rendern ändert. Über eine Ref bleibt `run` stabil.
  const fnRef = useRef(fn);
  useEffect(() => {
    fnRef.current = fn;
  }, [fn]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      window.clearTimeout(timer.current);
    };
  }, []);

  const run = useCallback(async () => {
    if (phase === 'running') return undefined;
    window.clearTimeout(timer.current);
    setPhase('running');
    setError(null);
    try {
      const result = await fnRef.current();
      if (!alive.current) return result;
      setPhase('success');
      timer.current = window.setTimeout(() => {
        if (alive.current) setPhase('idle');
      }, resetAfterMs);
      return result;
    } catch (e) {
      if (!alive.current) return undefined;
      setError(e instanceof Error ? e.message : 'Unbekannter Fehler');
      setPhase('error');
      // Fehler stehen länger: sie müssen gelesen werden können.
      timer.current = window.setTimeout(() => {
        if (alive.current) setPhase('idle');
      }, resetAfterMs * 2);
      return undefined;
    }
  }, [phase, resetAfterMs]);

  return { run, phase, error };
}
