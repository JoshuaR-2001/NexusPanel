/**
 * Hilfsfunktionen rund um die Auth-Metadaten des angemeldeten Users.
 *
 * Seit K7 liegt der eigentliche JWT als HttpOnly-Cookie beim Browser und ist
 * für JS unerreichbar. Für UI-Zwecke (Sichtbarkeitsgating, User-Anzeige) setzt
 * das Backend zusätzlich einen JS-lesbaren `nx_user`-Cookie mit
 * `{id, username, role}` — reine Metadaten, keine Sicherheitsentscheidung.
 * Autorisierung passiert IMMER serverseitig.
 */

interface UserMeta {
  id: number;
  username?: string;
  role?: string;
}

// B1: `decodeJwt` samt `base64UrlDecode` und `JwtPayload`-Typ wurden entfernt.
// Der Client hat den JWT nirgends mehr selbst dekodiert — seit K7 kommt die
// User-Identität aus dem `nx_user`-Cookie (siehe getUserMeta), der Access-JWT
// ist HttpOnly und für JS unerreichbar. Ein clientseitiger JWT-Decoder prüft
// zudem nur das *Format*, nicht die Signatur, und verleitet Reviewer zu
// falschen Sicherheitsannahmen (Review-Punkt: "gefälschter JWT via URL-Param
// akzeptiert"). Deshalb ersatzlos gestrichen.

/**
 * Liest den `nx_user`-Cookie und gibt die Metadaten zurück, oder null wenn
 * kein User angemeldet ist (bzw. Cookie fehlt/beschädigt).
 */
export function getUserMeta(): UserMeta | null {
  const raw = document.cookie
    .split(';')
    .map((c) => c.trim())
    .find((c) => c.startsWith('nx_user='));
  if (!raw) return null;
  const encoded = raw.slice('nx_user='.length);
  try {
    const decoded = decodeURIComponent(encoded);
    const parsed = JSON.parse(decoded) as UserMeta;
    return typeof parsed.id === 'number' ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * Prüft ob (aus Client-Sicht) eine Session existiert. UI-only — der Server
 * validiert bei jeder Anfrage neu.
 */
export function isAuthenticated(): boolean {
  return getUserMeta() !== null;
}

/**
 * Liest die User-ID des angemeldeten Users aus dem `nx_user`-Cookie.
 * Gibt null zurück, wenn nicht angemeldet.
 */
export function getCurrentUserId(): number | null {
  return getUserMeta()?.id ?? null;
}

/**
 * Darf dieser User die Betreiber-Ebene sehen? UI-only — der Server prüft
 * bei jeder Anfrage neu. `super_mod` zählt mit, weil die Admin-Routen ihm
 * ebenfalls offenstehen.
 */
export function isOperator(): boolean {
  const role = getUserMeta()?.role;
  return role === 'super_admin' || role === 'super_mod';
}
