/**
 * Verbindungsadresse eines Servers — die Zeichenkette, die ein Spieler in
 * seinen Client eintippt.
 *
 * Hintergrund: Traefik hat keine UDP-Entrypoints, die vom Backend erzeugten
 * `traefik.udp.*`-Labels sind daher wirkungslos. Für Spiele ist Docker-Port-
 * Publishing der einzige Weg — die Domain allein genügt nur dort, wo etwas
 * den Hostnamen aus dem Protokoll lesen kann (Traefik bei HTTP, mc-router
 * bei Minecraft).
 */

import type { Server, Template } from '../types';

/** Templates, deren Protokoll den Hostnamen mitführt — dort entfällt der Port. */
const HOSTNAME_ROUTED_SLUGS = ['minecraft_java'];

/**
 * `port_mappings` ist ein JSON-Objekt `{"<container-port>/<protokoll>": <host-port>}`,
 * z. B. `{"27016/udp": 27018}`. `null` als Wert heißt: Zuweisung fehlgeschlagen
 * (siehe `sync_allocated_ports` im Backend).
 */
function parsePortMappings(raw: string | null): Array<{ containerPort: number; hostPort: number }> {
  if (!raw) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!parsed || typeof parsed !== 'object') return [];

  return Object.entries(parsed as Record<string, unknown>)
    .filter(([, hostPort]) => typeof hostPort === 'number')
    .map(([key, hostPort]) => ({
      containerPort: Number.parseInt(key, 10),
      hostPort: hostPort as number,
    }));
}

export function buildConnectionAddress(
  server: Server,
  template: Template | null,
  panelHost: string
): string {
  const ports = parsePortMappings(server.port_mappings);
  const domain = server.domain;

  // Ohne Template (API-Fehler beim Laden) bleibt nur die generische Form.
  if (!template) {
    if (!ports.length) return domain || '—';
    const host = domain || panelHost;
    return ports.map((p) => `${host}:${p.hostPort}`).join(', ');
  }

  if (domain) {
    // Traefik terminiert TLS und routet nach Hostnamen — kein Port nötig.
    if (template.routing === 'http') return `https://${domain}`;
    // mc-router liest den Hostnamen aus dem Minecraft-Handshake.
    if (HOSTNAME_ROUTED_SLUGS.includes(server.template_name)) return domain;
  }

  // Der Spiel-Port ist der Host-Port hinter `default_port`. Ist er nicht
  // gemappt, ist der erste zugewiesene Port die beste verfügbare Auskunft.
  const gamePort =
    ports.find((p) => p.containerPort === template.default_port)?.hostPort ?? ports[0]?.hostPort;

  if (gamePort === undefined) return domain || '—';

  return `${domain || panelHost}:${gamePort}`;
}
