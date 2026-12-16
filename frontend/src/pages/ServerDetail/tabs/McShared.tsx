/* Gemeinsame Bausteine der beiden Minecraft-Tabs (Mods und Modpacks).
 *
 * Beide zeigen dieselbe Trefferliste und dieselbe Versionsauswahl; einzig die
 * Endpunkte dahinter unterscheiden sich. Was hier steht, ist deshalb bewusst
 * ohne Wissen darueber geschrieben, ob es gerade um eine Mod, ein Plugin oder
 * ein Modpack geht — das entscheidet der aufrufende Tab.
 *
 * Kein eigenes CSS: die Tabs dieses Ordners gestalten mit Inline-Styles auf
 * den Tokens aus index.css (Muster SeModsTab). Eine Seiten-CSS-Datei wuerde
 * hier ausserdem die globalen Utility-Klassen ueberschreiben koennen — Vite
 * buendelt alles CSS in eine Datei, siehe Doku "Frontend".
 */
import type { CSSProperties, ReactNode } from 'react';
import { ExternalLink, Loader } from 'lucide-react';

export interface McInfo {
  type: string;
  game_version: string | null;
  supported: boolean;
  kind: 'mod' | 'plugin' | null;
  folder: string | null;
}

export interface McHit {
  source: string;
  project_id: string;
  slug: string | null;
  title: string | null;
  summary: string | null;
  icon_url: string | null;
  downloads: number;
  author: string | null;
  page_url: string | null;
}

export interface McVersion {
  source: string;
  version_id: string;
  name: string | null;
  version_number: string | null;
  game_versions: string[];
  loaders: string[];
  filename: string | null;
  size: number | null;
  released: string | null;
  channel: string;
  compatible: boolean;
}

export const boxStyle: CSSProperties = {
  border: '1px solid var(--line)',
  borderRadius: 'var(--r-md)',
  marginBottom: 16,
  background: 'var(--surface)',
  padding: 14,
};

export const hintStyle: CSSProperties = {
  fontSize: 'var(--t-lg)',
  color: 'var(--txt-mut)',
  marginBottom: 16,
};

/** Warnkasten in Statusfarbe — fuer Hinweise, die man gelesen haben muss. */
export function McWarn({ children }: { children: ReactNode }) {
  return (
    <div
      style={{
        border: '1px solid var(--warn-2)',
        borderRadius: 'var(--r-md)',
        background: 'var(--surface)',
        color: 'var(--txt)',
        padding: 12,
        marginBottom: 16,
        fontSize: 'var(--t-lg)',
      }}
    >
      {children}
    </div>
  );
}

/** „1234567" -> „1,2 Mio." — die genaue Zahl interessiert hier niemanden. */
export function formatDownloads(n: number): string {
  if (!n) return '—';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace('.', ',')} Mio.`;
  if (n >= 1_000) return `${Math.round(n / 1000)} Tsd.`;
  return String(n);
}

export function formatSize(bytes: number | null): string {
  if (!bytes) return '';
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} MB`;
  return `${Math.round(bytes / 1024)} KB`;
}

/** Fehlermeldung des Backends herausschaelen; der Client toastet sie ohnehin. */
export function errText(err: unknown, fallback: string): string {
  return (
    (err as { response?: { data?: { error?: { message?: string } } } })
      ?.response?.data?.error?.message || fallback
  );
}

interface SourceSwitchProps {
  value: string;
  onChange: (s: string) => void;
  options: { value: string; label: string }[];
  disabled?: boolean;
}

export function SourceSwitch({ value, onChange, options, disabled }: SourceSwitchProps) {
  return (
    <div style={{ display: 'flex', gap: 6, marginBottom: 12 }}>
      {options.map((o) => (
        <button
          key={o.value}
          className={value === o.value ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
          aria-pressed={value === o.value}
          disabled={disabled}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Ein Suchtreffer. Die Aktionsflaeche fuellt der aufrufende Tab. */
export function HitCard({ hit, children }: { hit: McHit; children?: ReactNode }) {
  return (
    <div
      style={{
        display: 'flex',
        gap: 12,
        alignItems: 'flex-start',
        padding: 10,
        borderTop: '1px solid var(--line)',
      }}
    >
      {hit.icon_url ? (
        <img
          src={hit.icon_url}
          alt=""
          width={44}
          height={44}
          style={{ borderRadius: 'var(--r-sm)', flex: 'none', objectFit: 'cover' }}
        />
      ) : (
        <div
          style={{
            width: 44, height: 44, flex: 'none',
            borderRadius: 'var(--r-sm)', background: 'var(--surface-hi)',
          }}
        />
      )}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6 }}>
          {hit.page_url ? (
            <a href={hit.page_url} target="_blank" rel="noreferrer"
               style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              {hit.title || hit.slug} <ExternalLink size={12} />
            </a>
          ) : (
            <span>{hit.title || hit.slug}</span>
          )}
        </div>
        <div style={{ fontSize: 'var(--t-base)', color: 'var(--txt-mut)' }}>{hit.summary}</div>
        <div style={{ fontSize: 'var(--t-sm)', color: 'var(--txt-dim)', marginTop: 2 }}>
          {hit.author ? `${hit.author} · ` : ''}{formatDownloads(hit.downloads)} Downloads
        </div>
        {children}
      </div>
    </div>
  );
}

interface VersionPickerProps {
  versions: McVersion[];
  loading: boolean;
  busyId: string | null;
  onPick: (v: McVersion) => void;
  actionLabel: string;
}

/**
 * Versionsauswahl.
 *
 * Unpassende Versionen stehen mit in der Liste und sind nur markiert — das
 * Backend siebt sie bewusst nicht aus, weil die Anbieterangaben unvollstaendig
 * sind (siehe services/mods.list_versions).
 */
export function VersionPicker({ versions, loading, busyId, onPick, actionLabel }: VersionPickerProps) {
  if (loading) {
    return (
      <div style={{ padding: '8px 0', color: 'var(--txt-mut)', fontSize: 'var(--t-base)' }}>
        <Loader size={13} className="spin" /> Versionen werden geladen…
      </div>
    );
  }
  if (versions.length === 0) {
    return (
      <div style={{ padding: '8px 0', color: 'var(--txt-mut)', fontSize: 'var(--t-base)' }}>
        Keine Versionen gefunden.
      </div>
    );
  }
  return (
    <div style={{ marginTop: 8, borderTop: '1px solid var(--line)' }}>
      {versions.map((v) => (
        <div
          key={v.version_id}
          style={{
            display: 'flex', alignItems: 'center', gap: 8,
            padding: '6px 0', fontSize: 'var(--t-base)',
          }}
        >
          <span style={{ flex: 1, minWidth: 0, color: v.compatible ? 'var(--txt)' : 'var(--txt-dim)' }}>
            {v.name || v.version_number || v.version_id}
            {v.game_versions.length > 0 && (
              <span style={{ color: 'var(--txt-dim)' }}> · {v.game_versions.slice(0, 3).join(', ')}</span>
            )}
            {v.filename && (
              <span style={{ color: 'var(--txt-dim)', fontFamily: 'var(--mono)' }}>
                {' '}· {v.filename} {formatSize(v.size)}
              </span>
            )}
          </span>
          {v.channel !== 'release' && <span className="pill warn">{v.channel}</span>}
          {!v.compatible && (
            <span className="pill warn" title="Passt laut Anbieter nicht zu Spielversion oder Loader dieses Servers">
              unpassend
            </span>
          )}
          <button
            className="btn btn-secondary btn-sm"
            disabled={busyId !== null}
            onClick={() => onPick(v)}
          >
            {busyId === v.version_id ? <Loader size={13} className="spin" /> : actionLabel}
          </button>
        </div>
      ))}
    </div>
  );
}
