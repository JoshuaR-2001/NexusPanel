/**
 * Frontend-Grundkonfiguration.
 *
 * BASE_DOMAIN ist die Domain, unter der Game-Server-Subdomains liegen
 * (z.B. "meinserver.<base-domain>"). Sie wird zur Build-Zeit als
 * VITE_BASE_DOMAIN eingespeist (Dockerfile + docker-compose build.args);
 * Default ist ein generischer Platzhalter, damit keine Betreiber-Domain
 * im Repo steht.
 */
export const BASE_DOMAIN: string = import.meta.env.VITE_BASE_DOMAIN || 'example.com'