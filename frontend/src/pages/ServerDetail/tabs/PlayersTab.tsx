import { useEffect, useState } from 'react';
import { Users, RefreshCw, Ban, LogOut as KickIcon, Shield, ShieldOff } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import { useLiveTopic } from '../../../context/EventsContext';

interface Player {
  name: string;
  identifier: string;
  faction?: string;
  promote_level?: number | string | null;
}

/* Space Engineers hat weder RCON noch (unter Wine) eine nutzbare Remote API.
   Admins und Banns laufen deshalb ueber die Listen in der Instanz-Config
   und werden mit dem naechsten Server-Neustart wirksam. */
interface SeAdminsResponse {
  admins: string[];
  banned: string[];
}

interface Props {
  orgId: string;
  serverId: string;
  templateName?: string;
}

// Liefert die RCON-Befehle fuer Kick/Ban je nach Game-Engine.
// Minecraft (vanilla/paper/forge → Praefix `minecraft`): `kick <name>` / `ban <name>`.
// Palworld benoetigt SteamID mit `steam_`-Praefix.
// Default = Palworld (bestehendes Verhalten, kein Bruch fuer alte Server).
function buildKickBanCommands(
  templateName: string | undefined,
  name: string,
  identifier: string,
): { kick: string; ban: string } {
  const tpl = (templateName ?? '').toLowerCase();
  if (tpl.startsWith('minecraft')) {
    return { kick: `kick ${name}`, ban: `ban ${name}` };
  }
  // Palworld-Default
  const id = identifier.startsWith('steam_') ? identifier : `steam_${identifier}`;
  return { kick: `KickPlayer ${id}`, ban: `BanPlayer ${id}` };
}

export default function PlayersTab({ orgId, serverId, templateName }: Props) {
  const [players, setPlayers] = useState<Player[]>([]);
  const [admins, setAdmins] = useState<string[]>([]);
  const [banned, setBanned] = useState<string[]>([]);
  const [adminInput, setAdminInput] = useState('');
  const [banInput, setBanInput] = useState('');
  const [error, setError] = useState('');

  const isSpaceEngineers = (templateName ?? '').toLowerCase().startsWith('space_engineers');
  const seBase = `/api/orgs/${orgId}/servers/${serverId}/se`;

  // Einmal laden, damit die Liste sofort steht. Danach schickt der
  // Backend-Sampler `server.players` — statt dass jeder offene Tab im
  // 5-Sekunden-Takt selbst abfragt. silent=true beim Erstabruf, damit der
  // globale Toast nicht aufploppt, wenn RCON gerade nicht erreichbar ist;
  // die Fehlermeldung erscheint stattdessen direkt in der Tabelle.
  useEffect(() => {
    fetchPlayers();
  }, [orgId, serverId]);

  useLiveTopic(`server:${serverId}`, (event) => {
    if (event.type === 'resync') {
      void fetchPlayers();
      return;
    }
    if (event.type !== 'server.players') return;

    const incoming = (event.data as { players?: Player[] }).players;
    if (Array.isArray(incoming)) {
      setPlayers(incoming);
      setError('');
    }
  });

  // SE: Die VRage Remote API funktioniert unter Wine nicht (Keen nutzt
  // Windows' http.sys, das Wine nicht implementiert — der Port lauscht,
  // antwortet aber nie). Die Spielerliste kommt daher aus dem Log
  // (log_parse, Namen ohne SteamID); Admin-/Bann-Listen laufen ueber die
  // Server-Config und brauchen einen Neustart.
  async function fetchPlayers() {
    try {
      const data = await api.get<Player[]>(
        `/api/orgs/${orgId}/servers/${serverId}/players`,
        { silent: true },
      );
      setPlayers(Array.isArray(data) ? data : []);
      setError('');
    } catch (e: unknown) {
      setPlayers([]);
      const msg = e instanceof Error ? e.message : '';
      setError(
        msg ||
          'Spielerliste konnte nicht abgerufen werden (RCON nicht verfügbar oder Server offline).',
      );
    }
    if (isSpaceEngineers) {
      try {
        const cfg = await api.get<SeAdminsResponse>(`${seBase}/admins`, { silent: true });
        setAdmins(cfg.admins || []);
        setBanned(cfg.banned || []);
      } catch { /* Config nicht lesbar — Listen bleiben wie sie sind */ }
    }
  }

  async function kickPlayer(name: string, identifier: string) {
    if (!confirm(`"${name}" wirklich kicken?`)) return;
    try {
      if (isSpaceEngineers) {
        await api.post(`${seBase}/players/${identifier}/kick`, {});
      } else {
        const { kick } = buildKickBanCommands(templateName, name, identifier);
        await api.post(`/api/orgs/${orgId}/servers/${serverId}/rcon`, { command: kick });
      }
      showToast(`${name} gekickt`, 'success');
      fetchPlayers();
    } catch {
      // Toast wird vom API-Client angezeigt
    }
  }

  async function banPlayer(name: string, identifier: string) {
    if (!confirm(`"${name}" wirklich bannen?`)) return;
    try {
      if (isSpaceEngineers) {
        await api.post(`${seBase}/players/${identifier}/ban`, {});
      } else {
        const { ban } = buildKickBanCommands(templateName, name, identifier);
        await api.post(`/api/orgs/${orgId}/servers/${serverId}/rcon`, { command: ban });
      }
      showToast(`${name} gebannt`, 'success');
      fetchPlayers();
    } catch {
      // Toast wird vom API-Client angezeigt
    }
  }

  // SE: Admin-/Bann-Listen der Config setzen (wirksam nach Neustart).
  async function saveList(kind: 'admins' | 'banned', next: string[]) {
    try {
      const res = await api.put<SeAdminsResponse & { message: string }>(
        `${seBase}/${kind}`,
        kind === 'admins' ? { admins: next } : { banned: next },
      );
      setAdmins(res.admins || []);
      setBanned(res.banned || []);
      showToast(res.message, 'success');
      return true;
    } catch {
      return false; // Toast kommt vom API-Client
    }
  }

  async function addId(kind: 'admins' | 'banned') {
    const raw = (kind === 'admins' ? adminInput : banInput).trim();
    if (!/^\d{10,20}$/.test(raw)) {
      showToast('Bitte eine gültige SteamID64 eingeben (17 Ziffern).', 'error');
      return;
    }
    const current = kind === 'admins' ? admins : banned;
    if (current.includes(raw)) {
      showToast('Diese SteamID steht bereits in der Liste.', 'error');
      return;
    }
    if (await saveList(kind, [...current, raw])) {
      if (kind === 'admins') setAdminInput(''); else setBanInput('');
    }
  }

  async function removeId(kind: 'admins' | 'banned', sid: string) {
    const current = kind === 'admins' ? admins : banned;
    await saveList(kind, current.filter((x) => x !== sid));
  }

  return (
    <div>
      <div className="section">
        <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ fontSize: 15, margin: 0 }}>Spielerliste</h2>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <span style={{ fontSize: 12, color: 'var(--txt)' }}>{players.length} Spieler online</span>
            <button className="btn btn-secondary btn-sm" onClick={fetchPlayers} disabled={false}>
              <RefreshCw size={14} /> Aktualisieren
            </button>
          </div>
        </div>

        {error && players.length === 0 ? (
          <div className="empty-state">
            <Users size={40} strokeWidth={1.2} />
            <h3>Spieler nicht verfügbar</h3>
            <p>{error}</p>
          </div>
        ) : players.length === 0 ? (
          <div className="empty-state">
            <Users size={40} strokeWidth={1.2} />
            <h3>Keine Spieler online</h3>
            <p>Sobald Spieler dem Server beitreten, erscheinen sie hier.</p>
          </div>
        ) : (
          <table className="player-table">
            <thead>
              <tr>
                <th>Spielername</th>
                <th>Steam-ID</th>
                <th>Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {players.map((p) => (
                <tr key={p.identifier || p.name}>
                  <td style={{ fontWeight: 500 }}>
                    {p.name}
                    {isSpaceEngineers && p.identifier && admins.includes(p.identifier) && (
                      <span title="Admin (laut Config)" style={{ marginLeft: 6, verticalAlign: 'middle', color: 'var(--acc)' }}>
                        <Shield size={12} />
                      </span>
                    )}
                  </td>
                  <td><code style={{ fontSize: 11 }}>{p.identifier || '—'}</code></td>
                  <td>
                    {isSpaceEngineers ? (
                      /* SE liefert im Log keine SteamID (maskiert) und hat
                         weder RCON noch nutzbare Remote API — Aktionen pro
                         Zeile sind daher nicht moeglich. */
                      <span style={{ fontSize: 12, color: 'var(--txt-mut)' }}>
                        über Admin-/Bann-Liste unten
                      </span>
                    ) : (
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                        <button className="player-action" title="Kicken" onClick={() => kickPlayer(p.name, p.identifier)}>
                          <KickIcon size={12} /> Kick
                        </button>
                        <button className="player-action danger" title="Bannen" onClick={() => banPlayer(p.name, p.identifier)}>
                          <Ban size={12} /> Ban
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {isSpaceEngineers && (
        <div className="section" style={{ marginTop: 16 }}>
          <h2 style={{ fontSize: 15, margin: '0 0 8px' }}>Administratoren &amp; Banns</h2>
          <p style={{ fontSize: 12, color: 'var(--txt-mut)', marginTop: 0 }}>
            Space Engineers hat kein RCON, und die Remote API funktioniert unter Wine nicht —
            Admin- und Bann-Rechte werden deshalb über die Server-Config vergeben und
            gelten ab dem <strong>nächsten Server-Neustart</strong>. Benötigt wird die{' '}
            <strong>SteamID64</strong> (17 Ziffern) des Spielers — z. B. über{' '}
            <a href="https://steamid.io" target="_blank" rel="noreferrer">steamid.io</a> aus dem
            Steam-Profil auslesbar.
          </p>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 20 }}>
            {(['admins', 'banned'] as const).map((kind) => {
              const list = kind === 'admins' ? admins : banned;
              const value = kind === 'admins' ? adminInput : banInput;
              const setValue = kind === 'admins' ? setAdminInput : setBanInput;
              return (
                <div key={kind}>
                  <h3 style={{ fontSize: 13, margin: '0 0 8px', display: 'flex', alignItems: 'center', gap: 6 }}>
                    {kind === 'admins' ? <Shield size={14} /> : <Ban size={14} />}
                    {kind === 'admins' ? 'Administratoren' : 'Gebannte Spieler'} ({list.length})
                  </h3>
                  <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
                    <input
                      type="text"
                      placeholder="SteamID64 (z. B. 76561198…)"
                      value={value}
                      onChange={(e) => setValue(e.target.value)}
                      onKeyDown={(e) => { if (e.key === 'Enter') addId(kind); }}
                      style={{ flex: 1 }}
                    />
                    <button className="btn btn-primary btn-sm" onClick={() => addId(kind)}>
                      Hinzufügen
                    </button>
                  </div>
                  {list.length === 0 ? (
                    <p style={{ fontSize: 12, color: 'var(--txt-mut)', margin: 0 }}>
                      {kind === 'admins' ? 'Noch keine Administratoren eingetragen.' : 'Niemand gebannt.'}
                    </p>
                  ) : (
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      {list.map((sid) => (
                        <span key={sid} style={{
                          display: 'inline-flex', alignItems: 'center', gap: 6,
                          border: '1px solid var(--line)', borderRadius: 6, padding: '4px 8px', fontSize: 12,
                        }}>
                          {kind === 'admins'
                            ? <Shield size={12} style={{ color: 'var(--acc)' }} />
                            : <Ban size={12} style={{ color: 'var(--err)' }} />}
                          <code>{sid}</code>
                          <button
                            className="player-action"
                            title="Aus der Liste entfernen (wirksam nach Neustart)"
                            onClick={() => removeId(kind, sid)}
                          >
                            {kind === 'admins' ? <ShieldOff size={12} /> : <KickIcon size={12} />}
                          </button>
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
