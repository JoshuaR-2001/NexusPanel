import { useEffect, useRef } from 'react';

/**
 * Wie setInterval, aber im verdeckten Tab ruht der Abruf. Wird der Tab wieder sichtbar und ist
 * dabei mindestens ein Takt ausgefallen, läuft `fn` sofort einmal — die Anzeige ist dann so frisch
 * wie mit durchlaufendem Intervall. `ms = null` schaltet das Intervall ab.
 */
export function useVisibleInterval(fn: () => void, ms: number | null) {
  const fnRef = useRef(fn);
  useEffect(() => { fnRef.current = fn; });

  useEffect(() => {
    if (ms === null) return;
    let missed = false;
    const tick = () => {
      if (document.visibilityState === 'hidden') { missed = true; return; }
      fnRef.current();
    };
    const onVisible = () => {
      if (document.visibilityState === 'hidden' || !missed) return;
      missed = false;
      fnRef.current();
    };
    const iv = setInterval(tick, ms);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      clearInterval(iv);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [ms]);
}
