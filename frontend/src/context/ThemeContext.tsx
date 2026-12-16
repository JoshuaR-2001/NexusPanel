import { createContext, useContext, useEffect, useState } from 'react';
import { api } from '../api/client';
import { getCurrentUserId } from '../utils/auth';
import { useOrg } from './OrgContext';

/**
 * Rollenfarbe. Deep Console ist dark-only — der frühere Light/Dark-Umschalter
 * ist mit dem Redesign entfallen (Spec §3).
 *
 * Die Rollenfarbe überschreibt weiterhin den Akzent global (Spec §9.4). Der
 * Betreiber-Modus setzt sein Cyan auf `body.operator` und schlägt damit die
 * Inline-Werte, die hier auf <html> landen — Cyan gewinnt dort immer.
 */
interface ThemeContextValue {
  roleColorEnabled: boolean;
  setRoleColorEnabled: (enabled: boolean) => void;
  roleColor: string | null;
}

const ThemeContext = createContext<ThemeContextValue>({
  roleColorEnabled: false,
  setRoleColorEnabled: () => {},
  roleColor: null,
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const { currentOrg } = useOrg();
  const [roleColorEnabled, setRoleColorEnabledState] = useState<boolean>(() => {
    const saved = localStorage.getItem('roleColorEnabled');
    return saved === 'true';
  });
  const [roleColor, setRoleColor] = useState<string | null>(null);

  // Wrapper für State-Update mit localStorage sync
  function setRoleColorEnabled(enabled: boolean) {
    setRoleColorEnabledState(enabled);
    localStorage.setItem('roleColorEnabled', enabled ? 'true' : 'false');
  }

  // Rolle laden und Farbe setzen — nur wenn Org gesetzt ist.
  // Race-Schutz: bei schnellem Org-Wechsel verwerfen wir das Ergebnis
  // alter Requests, sonst überschreibt eine späte Antwort den State der
  // neuen Org. Dependency auf currentOrg.id (primitiv), nicht das ganze
  // Objekt — Object-Identitätswechsel würde sonst überflüssig refetchen.
  // Ausgeschaltet wird die Farbe nie angewendet, also auch nicht geladen.
  const currentOrgId = currentOrg?.id ?? null;
  useEffect(() => {
    if (currentOrgId === null || !roleColorEnabled) return;
    let cancelled = false;

    (async () => {
      try {
        const members = await api.get<any[]>(`/api/orgs/${currentOrgId}/members`);
        if (cancelled) return;
        const userId = getCurrentUserId();
        const me = members.find((m) => m.user_id === userId);

        if (me) {
          const roleId = me.assigned_role_id || me.role_id;
          if (roleId) {
            const roles = await api.get<any[]>(`/api/orgs/${currentOrgId}/roles`);
            if (cancelled) return;
            const myRole = roles.find((r) => r.id === roleId);
            if (myRole?.color) {
              setRoleColor(myRole.color);
              return;
            }
          }
          setRoleColor('#3b82f6');
        } else {
          setRoleColor('#3b82f6');
        }
      } catch {
        if (!cancelled) setRoleColor('#3b82f6');
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [currentOrgId, roleColorEnabled]);

  // Rollenfarbe anwenden. #3b82f6 gilt weiterhin als „Standardfarbe" und
  // bedeutet: kein Eingriff, die Tokens aus index.css bleiben stehen.
  //
  // --acc-r muss zwingend mitgesetzt werden: das gesamte Tokensystem baut
  // Alphaflächen über rgba(var(--acc-r), …). Ohne das Tripel blieben alle
  // halbtransparenten Flächen violett, während die Volltonflächen umfärben.
  useEffect(() => {
    const root = document.documentElement;
    const isStandardBlue = roleColor?.toLowerCase() === '#3b82f6';

    if (!roleColorEnabled || !roleColor || isStandardBlue) {
      for (const prop of ['--acc', '--acc-hi', '--acc-dim', '--acc-r']) {
        root.style.removeProperty(prop);
      }
      return;
    }

    root.style.setProperty('--acc', roleColor);
    root.style.setProperty('--acc-hi', liftForText(roleColor));
    root.style.setProperty('--acc-dim', adjustColor(roleColor, -40));
    root.style.setProperty('--acc-r', hexToRgbTriple(roleColor));
  }, [roleColorEnabled, roleColor]);

  return (
    <ThemeContext.Provider value={{ roleColorEnabled, setRoleColorEnabled, roleColor }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  return useContext(ThemeContext);
}

// Helper: Farbe abdunkeln/aufhellen
function adjustColor(hex: string, amount: number): string {
  const num = parseInt(hex.replace('#', ''), 16);
  const r = Math.max(0, Math.min(255, (num >> 16) + amount));
  const g = Math.max(0, Math.min(255, ((num >> 8) & 0x00ff) + amount));
  const b = Math.max(0, Math.min(255, (num & 0x0000ff) + amount));
  return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`;
}

// RGB-Tripel „r, g, b" für rgba(var(--acc-r), …)
function hexToRgbTriple(hex: string): string {
  const num = parseInt(hex.replace('#', ''), 16);
  return `${(num >> 16) & 0xff}, ${(num >> 8) & 0xff}, ${num & 0xff}`;
}

// --acc-hi trägt Text auf dunklem Grund. Eine sehr dunkle Rollenfarbe würde
// dort unter AA fallen, deshalb wird nur diese eine abgeleitete Farbe auf
// eine Mindesthelligkeit gehoben. Die Flächenfarbe (--acc) bleibt unangetastet
// — sie ist die Farbe, die der Nutzer gewählt hat.
function liftForText(hex: string): string {
  let c = adjustColor(hex, 25);
  for (let i = 0; i < 6 && relLuminance(c) < 0.28; i++) {
    c = adjustColor(c, 22);
  }
  return c;
}

function relLuminance(hex: string): number {
  const num = parseInt(hex.replace('#', ''), 16);
  const ch = [(num >> 16) & 0xff, (num >> 8) & 0xff, num & 0xff].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}
