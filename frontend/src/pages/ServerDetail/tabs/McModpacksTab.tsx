/* Modpack-Wahl fuer Minecraft Java.
 *
 * Anders als einzelne Mods laeuft ein Pack nicht ueber Dateien, sondern ueber
 * Container-ENV: das Image laedt es beim Start selbst. ENV wird beim
 * **Erzeugen** des Containers festgeschrieben — ein gesetztes Pack wirkt
 * deshalb erst nach einem Neuerstellen (Recreate), nicht nach einem Neustart.
 *
 * Die vorhandene Welt bleibt dabei erhalten: das Image entfernt Weltdaten nie
 * von sich aus, und ``CF_SET_LEVEL_FROM`` — der einzige Schalter, der die Welt
 * durch die des Packs ersetzen wuerde — wird vom Backend nie gesetzt.
 */
import { useEffect, useState } from 'react';
import { Boxes, Loader, RefreshCw, Search, Trash2 } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import {
  HitCard, McWarn, SourceSwitch, VersionPicker, boxStyle, errText, hintStyle,
} from './McShared';
import type { McHit, McVersion } from './McShared';

interface Current {
  source: string | null;
  slug: string | null;
  version_id: string | null;
}

interface Props {
  orgId: string;
  serverId: string;
}

const QUELLEN = [
  { value: 'modrinth', label: 'Modrinth' },
  { value: 'curseforge', label: 'CurseForge' },
];

export default function McModpacksTab({ orgId, serverId }: Props) {
  const base = `/api/orgs/${orgId}/servers/${serverId}/minecraft`;

  const [current, setCurrent] = useState<Current | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [source, setSource] = useState('modrinth');
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<McHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);

  const [openHit, setOpenHit] = useState<string | null>(null);
  const [versions, setVersions] = useState<McVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);

  const [busy, setBusy] = useState<string | null>(null);
  const [needsRecreate, setNeedsRecreate] = useState(false);

  useEffect(() => {
    let aktiv = true;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const c = await api.get<Current>(`${base}/modpacks`);
        if (aktiv) setCurrent(c);
      } catch (err: unknown) {
        if (aktiv) setError(errText(err, 'Die Modpack-Einstellung konnte nicht geladen werden'));
      } finally {
        if (aktiv) setLoading(false);
      }
    })();
    return () => { aktiv = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, serverId]);

  async function suchen() {
    if (!query.trim()) return;
    setSearching(true);
    setOpenHit(null);
    try {
      const res = await api.get<{ results: McHit[] }>(`${base}/modpacks/search`, {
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
        `${base}/modpacks/${hit.source}/${encodeURIComponent(hit.project_id)}/versions`,
      );
      setVersions(res.versions || []);
    } catch {
      setVersions([]);
    } finally {
      setVersionsLoading(false);
    }
  }

  function bestaetigt(titel: string): boolean {
    return window.confirm(
      `Modpack „${titel}" setzen?\n\n` +
      'Der Server muss danach neu erstellt werden (Recreate); der erste Start ' +
      'laedt das Pack und dauert einige Minuten.\n\n' +
      'Die vorhandene Welt bleibt erhalten, passt aber unter Umstaenden nicht ' +
      'mehr zum neuen Modsatz — zurueck auf das bisherige Pack stellt sie wieder her. ' +
      'Wechselt das Pack die Minecraft-Version, ist das nicht umkehrbar.',
    );
  }

  async function setzen(hit: McHit, version: McVersion | null) {
    const titel = hit.title || hit.slug || '';
    if (!bestaetigt(titel)) return;
    const slug = hit.slug || String(hit.project_id);
    setBusy(version ? version.version_id : `latest:${hit.project_id}`);
    try {
      const res = await api.post<{ message: string; needs_recreate: boolean }>(
        `${base}/modpacks`,
        { source: hit.source, slug, version_id: version ? version.version_id : null },
      );
      showToast(res.message, 'success');
      setNeedsRecreate(Boolean(res.needs_recreate));
      setOpenHit(null);
      const c = await api.get<Current>(`${base}/modpacks`);
      setCurrent(c);
    } catch { /* Toast kommt vom Client */ }
    finally { setBusy(null); }
  }

  /* Der einzige Weg zurueck zu einem Server ohne Pack. Der Konfig-Tab sperrt
     `TYPE` bei aktivem Pack und das Backend bewahrt den Wert — ohne diesen
     Knopf liesse sich ein Modpack-Server nicht mehr verlassen. */
  async function entfernen() {
    if (!window.confirm(
      'Modpack entfernen?\n\n' +
      `Der Servertyp geht zurueck auf Paper, die Minecraft-Version auf LATEST. ` +
      'Der Server muss danach neu erstellt werden (Recreate).\n\n' +
      'Die vorhandene Welt bleibt liegen, wurde aber von den Mods des Packs ' +
      'erzeugt — ohne diese Mods laesst sie sich meist nicht mehr laden.',
    )) return;
    setBusy('clear');
    try {
      const res = await api.delete<{ message: string; needs_recreate: boolean }>(`${base}/modpacks`);
      showToast(res.message, 'success');
      setNeedsRecreate(Boolean(res.needs_recreate));
      const c = await api.get<Current>(`${base}/modpacks`);
      setCurrent(c);
    } catch { /* Toast kommt vom Client */ }
    finally { setBusy(null); }
  }

  async function neuErstellen() {
    if (!window.confirm(
      'Server jetzt neu erstellen?\n\n' +
      'Der Container wird neu aufgebaut, die Datentraeger (Welt, Konfiguration) ' +
      'bleiben erhalten. Der Server ist waehrenddessen offline.',
    )) return;
    setBusy('recreate');
    try {
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/recreate`, {});
      showToast('Server neu erstellt — der erste Start laedt das Pack.', 'success');
      setNeedsRecreate(false);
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

  return (
    <div style={{ maxWidth: 900 }}>
      <p style={hintStyle}>
        Ein Modpack bringt seinen Modsatz selbst mit — das Image laedt es beim Start
        herunter. Die Einstellung wirkt erst nach einem <strong>Neuerstellen</strong>{' '}
        des Servers. Die vorhandene Welt bleibt dabei erhalten.
      </p>

      {needsRecreate && (
        <McWarn>
          Das Pack ist gespeichert, aber noch nicht aktiv — dafuer muss der Server
          neu erstellt werden.{' '}
          <button className="btn btn-primary btn-sm" onClick={neuErstellen} disabled={busy !== null}>
            {busy === 'recreate' ? <Loader size={13} className="spin" /> : <RefreshCw size={13} />}
            {' '}Jetzt neu erstellen
          </button>
        </McWarn>
      )}

      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <Boxes size={16} /> Aktuelles Pack
        </h4>
        {current?.slug ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div style={{ fontSize: 'var(--t-lg)' }}>
              <strong>{current.slug}</strong>{' '}
              <span className="pill acc">{current.source}</span>{' '}
              <span style={{ color: 'var(--txt-mut)' }}>
                {current.version_id ? `Version ${current.version_id}` : 'neueste Version'}
              </span>
            </div>
            <button
              className="btn btn-secondary btn-sm"
              onClick={entfernen}
              disabled={busy !== null}
              style={{ marginLeft: 'auto' }}
            >
              {busy === 'clear' ? <Loader size={13} className="spin" /> : <Trash2 size={13} />}
              {' '}Pack entfernen
            </button>
          </div>
        ) : (
          <p style={{ fontSize: 'var(--t-lg)', color: 'var(--txt-mut)', margin: 0 }}>
            Kein Modpack gesetzt — der Server laeuft mit seinem eigenen Modsatz.
          </p>
        )}
      </div>

      <div style={boxStyle}>
        <h4 style={{ margin: '0 0 10px', display: 'flex', alignItems: 'center', gap: 8 }}>
          <Search size={16} /> Modpack suchen
        </h4>

        <SourceSwitch value={source} onChange={(s) => { setSource(s); setHits([]); setSearched(false); }}
                      options={QUELLEN} disabled={busy !== null} />

        {source === 'modrinth' && (
          <McWarn>
            Fuer Modrinth-Packs ist das Verhalten bei einer bereits bespielten Welt
            nicht dokumentiert und von uns nicht geprueft. Vor dem Einsatz auf einem
            bespielten Server an einem Testserver nachstellen.
          </McWarn>
        )}

        <div style={{ display: 'flex', gap: 8 }}>
          <input
            type="text"
            placeholder="Modpack suchen…"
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
                <div style={{ marginTop: 6, display: 'flex', gap: 6 }}>
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={() => setzen(h, null)}
                    disabled={busy !== null}
                  >
                    {busy === `latest:${h.project_id}`
                      ? <Loader size={13} className="spin" />
                      : <Boxes size={13} />} Neueste setzen
                  </button>
                  <button className="btn btn-secondary btn-sm" onClick={() => versionenOeffnen(h)}>
                    {openHit === key ? 'Versionen ausblenden' : 'Version waehlen'}
                  </button>
                </div>
                {openHit === key && (
                  <VersionPicker
                    versions={versions}
                    loading={versionsLoading}
                    busyId={busy}
                    actionLabel="Setzen"
                    onPick={(v) => setzen(h, v)}
                  />
                )}
              </HitCard>
            );
          })}
        </div>
      </div>
    </div>
  );
}
