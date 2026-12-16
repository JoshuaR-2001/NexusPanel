/* Space Engineers Mods-Tab — Einzelmods + Steam-Kollektionen.
 *
 * Mods stehen in der <Mods>-Sektion der SpaceEngineers-Dedicated.cfg;
 * Kollektionen werden benannt gefuehrt und koennen per "Aktualisieren"
 * neue Mods nachziehen (nur fehlende werden ergaenzt). Alle Aenderungen
 * wirken erst nach einem Server-Neustart — der Dedicated Server laedt
 * die Workshop-Mods dann selbst herunter. */
import { useEffect, useState } from 'react';
import {
  ExternalLink, FolderPlus, Loader, Package, Plus, RefreshCw, RotateCcw, Trash2,
} from 'lucide-react';
import { api, showToast } from '../../../api/client';

interface SeMod {
  id: string;
  name: string;
}

interface SeCollection {
  id: string;
  name: string;
  mod_count?: number;
  added_at?: string;
  last_refresh?: string;
}

interface ModsResponse {
  mods: SeMod[];
  collections: SeCollection[];
  message?: string;
  added?: number;
  skipped?: number;
}

interface Props {
  orgId: string;
  serverId: string;
}

export default function SeModsTab({ orgId, serverId }: Props) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mods, setMods] = useState<SeMod[]>([]);
  const [collections, setCollections] = useState<SeCollection[]>([]);
  const [modInput, setModInput] = useState('');
  const [collInput, setCollInput] = useState('');
  const [busy, setBusy] = useState<string | null>(null); // Key der laufenden Aktion
  const [restarting, setRestarting] = useState(false);

  const base = `/api/orgs/${orgId}/servers/${serverId}/se`;

  useEffect(() => { load(); }, [orgId, serverId]);

  function applyResponse(res: ModsResponse) {
    setMods(res.mods || []);
    setCollections(res.collections || []);
    if (res.message) showToast(res.message, 'success');
  }

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get<ModsResponse>(`${base}/mods`);
      setMods(res.mods || []);
      setCollections(res.collections || []);
    } catch (err: unknown) {
      const message = (err as { response?: { data?: { error?: { message?: string } } } })
        ?.response?.data?.error?.message || 'Mods konnten nicht geladen werden';
      setError(message);
    } finally {
      setLoading(false);
    }
  }

  async function addMod() {
    if (!modInput.trim()) return;
    setBusy('add-mod');
    try {
      applyResponse(await api.post<ModsResponse>(`${base}/mods`, { input: modInput.trim() }));
      setModInput('');
    } catch { /* toast vom client */ }
    finally { setBusy(null); }
  }

  async function removeMod(id: string) {
    setBusy(`mod-${id}`);
    try {
      applyResponse(await api.delete<ModsResponse>(`${base}/mods/${id}`));
    } catch { /* toast vom client */ }
    finally { setBusy(null); }
  }

  async function addCollection() {
    if (!collInput.trim()) return;
    setBusy('add-coll');
    try {
      applyResponse(await api.post<ModsResponse>(`${base}/collections`, { input: collInput.trim() }));
      setCollInput('');
    } catch { /* toast vom client */ }
    finally { setBusy(null); }
  }

  async function refreshCollection(id: string) {
    setBusy(`coll-${id}`);
    try {
      applyResponse(await api.post<ModsResponse>(`${base}/collections/${id}/refresh`, {}));
    } catch { /* toast vom client */ }
    finally { setBusy(null); }
  }

  async function removeCollection(id: string) {
    setBusy(`coll-${id}`);
    try {
      applyResponse(await api.delete<ModsResponse>(`${base}/collections/${id}`));
    } catch { /* toast vom client */ }
    finally { setBusy(null); }
  }

  async function restartServer() {
    setRestarting(true);
    try {
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/action`, { action: 'restart' });
      showToast('Server neu gestartet — Mods werden beim Start geladen.', 'success');
    } catch { /* toast vom client */ }
    finally { setRestarting(false); }
  }

  if (loading) return <div className="empty-state"><Loader size={18} className="spin" /> Laden...</div>;

  if (error) {
    return (
      <div className="empty-state">
        <p>{error}</p>
        <button className="btn btn-secondary btn-sm" onClick={load}>
          <RefreshCw size={14} /> Erneut versuchen
        </button>
      </div>
    );
  }

  const boxStyle = {
    border: '1px solid var(--line)', borderRadius: 6,
    marginBottom: 16, background: 'var(--surface)', padding: 14,
  } as const;

  return (
    <div style={{ maxWidth: 900 }}>
      <p style={{ fontSize: 13, color: 'var(--txt-mut)', marginBottom: 16 }}>
        Mods aus dem Steam Workshop. Aenderungen wirken erst nach einem{' '}
        <strong>Server-Neustart</strong> — der Server laedt die Mods dann selbst herunter
        (im Logs-Tab: <code>Downloading world mods</code>).
      </p>

      {/* === Kollektionen === */}
      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <FolderPlus size={16} /> Steam-Kollektionen
        </h4>
        <p style={{ fontSize: 12, color: 'var(--txt-mut)', marginTop: 0 }}>
          Fuegt alle Mods der Kollektion hinzu, die noch nicht in der Liste sind.{' '}
          <strong>Aktualisieren</strong> zieht spaeter ergaenzte Mods nach. Entfernen loescht
          nur den Kollektions-Eintrag — uebernommene Mods bleiben.
        </p>
        <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
          <input
            type="text"
            placeholder="Kollektions-URL oder ID (steamcommunity.com/sharedfiles/…)"
            value={collInput}
            onChange={(e) => setCollInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') addCollection(); }}
            style={{ flex: 1 }}
          />
          <button className="btn btn-primary" onClick={addCollection} disabled={busy !== null || !collInput.trim()}>
            {busy === 'add-coll' ? <Loader size={14} className="spin" /> : <Plus size={14} />} Hinzufuegen
          </button>
        </div>
        {collections.length === 0 ? (
          <p style={{ fontSize: 13, color: 'var(--txt-mut)', margin: 0 }}>Noch keine Kollektion hinterlegt.</p>
        ) : (
          <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse' }}>
            <tbody>
              {collections.map((c) => (
                <tr key={c.id} style={{ borderTop: '1px solid var(--line)' }}>
                  <td style={{ padding: '8px 6px', fontWeight: 600 }}>
                    <a
                      href={`https://steamcommunity.com/sharedfiles/filedetails/?id=${c.id}`}
                      target="_blank" rel="noreferrer"
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
                    >
                      {c.name} <ExternalLink size={12} />
                    </a>
                  </td>
                  <td style={{ padding: '8px 6px', color: 'var(--txt-mut)' }}>
                    {c.mod_count ?? '?'} Mods
                    {c.last_refresh ? ` · Stand ${new Date(c.last_refresh).toLocaleString()}` : ''}
                  </td>
                  <td style={{ padding: '8px 6px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => refreshCollection(c.id)}
                      disabled={busy !== null}
                      title="Neue Mods der Kollektion uebernehmen"
                    >
                      {busy === `coll-${c.id}` ? <Loader size={13} className="spin" /> : <RefreshCw size={13} />} Aktualisieren
                    </button>{' '}
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => removeCollection(c.id)}
                      disabled={busy !== null}
                      title="Kollektion entfernen (Mods bleiben)"
                    >
                      <Trash2 size={13} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* === Einzelne Mods === */}
      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <Package size={16} /> Mod-Liste ({mods.length})
        </h4>
        <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
          <input
            type="text"
            placeholder="Workshop-URL oder ID einer einzelnen Mod"
            value={modInput}
            onChange={(e) => setModInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') addMod(); }}
            style={{ flex: 1 }}
          />
          <button className="btn btn-primary" onClick={addMod} disabled={busy !== null || !modInput.trim()}>
            {busy === 'add-mod' ? <Loader size={14} className="spin" /> : <Plus size={14} />} Hinzufuegen
          </button>
        </div>
        {mods.length === 0 ? (
          <p style={{ fontSize: 13, color: 'var(--txt-mut)', margin: 0 }}>Keine Mods eingetragen — Vanilla.</p>
        ) : (
          <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse' }}>
            <tbody>
              {mods.map((m) => (
                <tr key={m.id} style={{ borderTop: '1px solid var(--line)' }}>
                  <td style={{ padding: '8px 6px' }}>
                    <a
                      href={`https://steamcommunity.com/sharedfiles/filedetails/?id=${m.id}`}
                      target="_blank" rel="noreferrer"
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
                    >
                      {m.name} <ExternalLink size={12} />
                    </a>
                  </td>
                  <td style={{ padding: '8px 6px', color: 'var(--txt-mut)', fontFamily: 'var(--mono)' }}>{m.id}</td>
                  <td style={{ padding: '8px 6px', textAlign: 'right' }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => removeMod(m.id)}
                      disabled={busy !== null}
                      title="Mod entfernen"
                    >
                      {busy === `mod-${m.id}` ? <Loader size={13} className="spin" /> : <Trash2 size={13} />}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <button className="btn btn-primary" onClick={restartServer} disabled={restarting || busy !== null}>
        {restarting ? <><Loader size={14} className="spin" /> Warte...</> : <><RotateCcw size={14} /> Server neustarten (Mods anwenden)</>}
      </button>
    </div>
  );
}
