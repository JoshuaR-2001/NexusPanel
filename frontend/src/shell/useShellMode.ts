import { useLocation } from 'react-router-dom';
import { ORG_AREAS, OPERATOR_AREAS, type Area } from './areas';

export type ShellMode = 'org' | 'operator';

/**
 * Der Modus hängt an der Route, nicht an einem eigenen Zustand. Dadurch
 * bleiben Lesezeichen auf /admin/* gültig und ein Neuladen landet im
 * richtigen Modus.
 */
export function useShellMode(): { mode: ShellMode; areas: Area[]; activeArea: Area | undefined } {
  const { pathname } = useLocation();
  const mode: ShellMode = pathname.startsWith('/admin') ? 'operator' : 'org';
  const areas = mode === 'operator' ? OPERATOR_AREAS : ORG_AREAS;

  // Längster passender Präfix gewinnt, damit /templates/builder unter
  // „Templates" aktiv bleibt und nicht bei „/" hängenbleibt.
  const byPrefix = [...areas]
    .sort((a, b) => b.to.length - a.to.length)
    .find((a) => (a.to === '/' ? pathname === '/' : pathname.startsWith(a.to)));

  // Umgezogene Seiten haben eine eigene Route, aber keinen eigenen Rail-Eintrag.
  const homeId = byPrefix ? undefined : resolveHomeArea(pathname);
  const activeArea = byPrefix ?? areas.find((a) => a.id === homeId);

  return { mode, areas, activeArea };
}

/**
 * Bereiche, die zwar eine eigene Route haben, aber unter einem Rail-Bereich
 * wohnen. Ohne diese Zuordnung stünde die Rail auf keinem aktiven Eintrag,
 * sobald man z. B. Rollen oder das Template-Wiki öffnet.
 */
export function resolveHomeArea(pathname: string): string | undefined {
  if (pathname.startsWith('/roles') || pathname.startsWith('/billing')) return 'einstellungen';
  if (pathname.startsWith('/docs')) return 'templates';
  if (pathname.startsWith('/activity')) return 'uebersicht';
  return undefined;
}
