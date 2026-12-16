/* Mod- und Plugin-Browser fuer Minecraft Java.
 *
 * Ob nach Mods oder nach Plugins gesucht wird, entscheidet der TYPE des
 * Servers — das Backend liefert das Ergebnis unter /minecraft/info. Ein Mod
 * auf einem Paper-Server wuerde still nicht laden; deshalb wird gar nicht
 * erst danach gesucht.
 *
 * Alles, was hier passiert, landet als Datei im Volume und wirkt erst nach
 * einem **Neustart** des Servers.
 */
import { useEffect, useState } from 'react';
import { Download, Loader, Package, RefreshCw, Search, Trash2, Upload } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import {
  HitCard, McWarn, SourceSwitch, VersionPicker, boxStyle, errText, hintStyle,
} from './McShared';
import type { McHit, McInfo, McVersion } from './McShared';

interface Installed {
  filename: string;
  source: string;
  title: string;
  project_id: string | null;
  version_id: string | null;
  installed_by: string | null;
  installed_at: string | null;
}

interface Props {
  orgId: string;
  serverId: string;
}

const QUELLEN = [
  { value: 'modrinth', label: 'Modrinth' },
  { value: 'curseforge', label: 'CurseForge' },
  { value: 'upload', label: 'Datei hochladen' },
];

export default function McModsTab({ orgId, serverId }: Props) {
  const base = `/api/orgs/${orgId}/servers/${serverId}/minecraft`;

  const [info, setInfo] = useState<McInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [source, setSource] = useState('modrinth');
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<McHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);

  // Offener Treffer der Versionsauswahl, Schluessel "quelle:projekt".
  const [openHit, setOpenHit] = useState<string | null>(null);
  const [versions, setVersions] = useState<McVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);

  const [installed, setInstalled] = useState<Installed[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [datei, setDatei] = useState<File | null>(null);

  const begriff = info?.kind === 'plugin' ? 'Plugin' : 'Mod';

  useEffect(() => {
    let aktiv = true;
    (async () => {
      setLoading(true);
      setError(null);
      // Mod-Liste gleichzeitig mit der Info anfragen statt danach. Still, weil sie
      // bei Servern ohne Mod-Unterstützung mit 400 antwortet; ein echter Fehler
      // wird unten über ladeBestand() mit Meldung wiederholt.
      const bestand = api.get<{ mods: Installed[] }>(`${base}/mods`, { silent: true });
      bestand.catch(() => {});
      try {
        const i = await api.get<McInfo>(`${base}/info`);
        if (!aktiv) return;
        setInfo(i);
        if (i.supported) {
          try {
            const res = await bestand;
            if (aktiv) setInstalled(res.mods || []);
          } catch {
            if (aktiv) await ladeBestand();
          }
        }
      } catch (err: unknown) {
        if (aktiv) setError(errText(err, 'Der Mod-Browser konnte nicht geladen werden'));
      } finally {
        if (aktiv) setLoading(false);
      }
    })();
    return () => { aktiv = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, serverId]);

  async function ladeBestand() {
    try {
      const res = await api.get<{ mods: Installed[] }>(`${base}/mods`);
      setInstalled(res.mods || []);
    } catch { /* Toast kommt vom Client */ }
  }

  async function suchen() {
    if (!query.trim() || source === 'upload') return;
    setSearching(true);
    setOpenHit(null);
    try {
      const res = await api.get<{ results: McHit[] }>(`${base}/mods/search`, {
        params: { source, q: query.trim() },
      });
      setHits(res.results || []);
      setSearched(true);
    } catch {
      setHits([]);
      setSearched(true);
    } finally {
      setSearching(false);
    }
  }

  async function versionenOeffnen(hit: McHit) {
    const key = `${hit.source}:${hit.project_id}`;
    if (openHit === key) { setOpenHit(null); return; }
    setOpenHit(key);
    setVersions([]);
    setVersionsLoading(true);
    try {
      const res = await api.get<{ versions: McVersion[] }>(
        `${base}/mods/${hit.source}/${encodeURIComponent(hit.project_id)}/versions`,
      );
      setVersions(res.versions || []);
    } catch {
      setVersions([]);
    } finally {
      setVersionsLoading(false);
    }
  }

  async function installieren(hit: McHit, v: McVersion) {
    setBusy(v.version_id);
    try {
      const res = await api.post<{ message: string }>(`${base}/mods`, {
        source: hit.source, project_id: String(hit.project_id), version_id: v.version_id,
      });
      showToast(res.message, 'success');
      setOpenHit(null);
      await ladeBestand();
    } catch { /* Toast kommt vom Client */ }
    finally { setBusy(null); }
  }

  async function hochladen() {
    if (!datei) return;
    setBusy('upload');
    try {
      const form = new FormData();
      form.append('file', datei);
      const res = await api.postForm<{ message: string }>(`${base}/mods/upload`, form);
      showToast(res.message, 'success');
      setDatei(null);
      await ladeBestand();
    } catch { /* Toast kommt vom Client */ }
    finally { setBusy(null); }
  }

  async function entfernen(name: string) {
    if (!window.confirm(`„${name}" aus ${info?.folder} loeschen?`)) return;
    setBusy(name);
    try {
      const res = await api.delete<{ message: string }>(
        `${base}/mods/${encodeURIComponent(name)}`,
      );
      showToast(res.message, 'success');
      await ladeBestand();
    } catch { /* Toast kommt vom Client */ }
    finally { setBusy(null); }
  }

  if (loading) {
    return <div className="empty-state"><Loader size={18} className="spin" /> Laden…</div>;
  }

  if (error) {
    return (
      <div className="empty-state">
        <p>{error}</p>
        <button className="btn btn-secondary btn-sm" onClick={() => window.location.reload()}>
          <RefreshCw size={14} /> Erneut versuchen
        </button>
      </div>
    );
  }

  if (info && !info.supported) {
    return (
      <div style={{ maxWidth: 900 }}>
        <McWarn>
          Der Servertyp <strong>{info.type}</strong> laedt weder Mods noch Plugins.
          Umstellen laesst sich das im Tab <strong>Konfiguration</strong> ueber
          das Feld <code>TYPE</code> — Paper oder Purpur fuer Plugins, Forge,
          NeoForge oder Fabric fuer Mods. Ein Wechsel des Typs braucht danach ein
          <strong> Neuerstellen</strong> des Servers.
        </McWarn>
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 900 }}>
      <p style={hintStyle}>
        {begriff}s werden nach <code>{info?.folder}</code> gelegt und wirken erst nach einem{' '}
        <strong>Neustart</strong> des Servers.
        {info?.game_version
          ? <> Gesucht wird fuer Minecraft <strong>{info.game_version}</strong>.</>
          : <> Der Server hat keine feste Spielversion gesetzt — es wird nicht danach gefiltert.</>}
      </p>

      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <Search size={16} /> {begriff} suchen
        </h4>

        <SourceSwitch value={source} onChange={(s) => { setSource(s); setHits([]); setSearched(false); }}
                      options={QUELLEN} disabled={busy !== null} />

        {source === 'upload' ? (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input
              type="file"
              accept=".jar"
              onChange={(e) => setDatei(e.target.files?.[0] || null)}
              style={{ flex: 1 }}
            />
            <button className="btn btn-primary" onClick={hochladen} disabled={!datei || busy !== null}>
              {busy === 'upload' ? <Loader size={14} className="spin" /> : <Upload size={14} />} Hochladen
            </button>
          </div>
        ) : (
          <>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                type="text"
                placeholder={`${begriff} suchen…`}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') suchen(); }}
                style={{ flex: 1 }}
              />
              <button className="btn btn-primary" onClick={suchen} disabled={searching || !query.trim()}>
                {searching ? <Loader size={14} className="spin" /> : <Search size={14} />} Suchen
              </button>
            </div>

            {searched && hits.length === 0 && !searching && (
              <p style={{ fontSize: 'var(--t-lg)', color: 'var(--txt-mut)', marginBottom: 0 }}>
                Keine Treffer.
              </p>
            )}

            <div style={{ marginTop: hits.length ? 8 : 0 }}>
              {hits.map((h) => {
                const key = `${h.source}:${h.project_id}`;
                return (
                  <HitCard hit={h} key={key}>
                    <div style={{ marginTop: 6 }}>
                      <button className="btn btn-secondary btn-sm" onClick={() => versionenOeffnen(h)}>
                        <Download size={13} /> {openHit === key ? 'Versionen ausblenden' : 'Installieren'}
                      </button>
                    </div>
                    {openHit === key && (
                      <VersionPicker
                        versions={versions}
                        loading={versionsLoading}
                        busyId={busy}
                        actionLabel="Installieren"
                        onPick={(v) => installieren(h, v)}
                      />
                    )}
                  </HitCard>
                );
              })}
            </div>
          </>
        )}
      </div>

      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <Package size={16} /> Installiert ({installed.length})
        </h4>
        {installed.length === 0 ? (
          <p style={{ fontSize: 'var(--t-lg)', color: 'var(--txt-mut)', margin: 0 }}>
            Der Ordner <code>{info?.folder}</code> ist leer.
          </p>
        ) : (
          <table style={{ width: '100%', fontSize: 'var(--t-lg)', borderCollapse: 'collapse' }}>
            <tbody>
              {installed.map((m) => (
                <tr key={m.filename} style={{ borderTop: '1px solid var(--line)' }}>
                  <td style={{ padding: '8px 6px' }}>
                    <div style={{ fontWeight: 600 }}>{m.title}</div>
                    <div style={{ fontSize: 'var(--t-sm)', color: 'var(--txt-dim)', fontFamily: 'var(--mono)' }}>
                      {m.filename}
                    </div>
                  </td>
                  <td style={{ padding: '8px 6px', color: 'var(--txt-mut)', whiteSpace: 'nowrap' }}>
                    {m.source === 'manual' ? 'manuell hinzugefuegt' : m.source}
                    {m.installed_by ? ` · ${m.installed_by}` : ''}
                  </td>
                  <td style={{ padding: '8px 6px', textAlign: 'right' }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => entfernen(m.filename)}
                      disabled={busy !== null}
                      title={`${begriff} entfernen`}
                    >
                      {busy === m.filename ? <Loader size={13} className="spin" /> : <Trash2 size={13} />}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p style={{ fontSize: 'var(--t-base)', color: 'var(--txt-dim)', margin: '10px 0 0' }}>
          Massgeblich ist der Ordner im Container. Was jemand ueber den Dateimanager
          hineinlegt, taucht hier als „manuell hinzugefuegt" auf.
          <strong> Entfernen setzt einen laufenden Container voraus.</strong>
        </p>
      </div>
    </div>
  );
}
