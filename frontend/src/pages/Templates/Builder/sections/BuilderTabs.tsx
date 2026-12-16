import { Plus, X, ChevronUp, ChevronDown } from 'lucide-react';
import type { DraftTemplate } from '../BuilderForm';

interface Props {
  draft: DraftTemplate;
  setDraft: (d: DraftTemplate) => void;
}

const BUILTIN_OPTIONS = [
  { value: 'builtin:overview', label: 'Übersicht (eingebaut)' },
  { value: 'builtin:stats', label: 'Monitoring (eingebaut)' },
  { value: 'builtin:console', label: 'Console (eingebaut)' },
  { value: 'builtin:logs', label: 'Logs (eingebaut)' },
  { value: 'builtin:files', label: 'Dateien (eingebaut)' },
  { value: 'builtin:backups', label: 'Backups (eingebaut)' },
  { value: 'builtin:schedules', label: 'Zeitpläne (eingebaut)' },
  { value: 'builtin:se-mods', label: 'Mods — Space Engineers (eingebaut)' },
  { value: 'builtin:mc-mods', label: 'Mods/Plugins — Minecraft (eingebaut)' },
  { value: 'builtin:mc-modpacks', label: 'Modpacks — Minecraft (eingebaut)' },
  { value: 'builtin:config', label: 'Konfiguration (eingebaut)' },
  { value: 'builtin:players', label: 'Spieler (eingebaut, nur Game-Server)' },
  { value: 'builtin:code', label: 'Code (eingebaut, nur Runner)' },
  { value: 'builtin:env', label: 'Env (eingebaut, nur Runner)' },
  { value: 'builtin:runner-config', label: 'Runner-Config (eingebaut, nur Runner)' },
];

const DATA_OPTIONS = [
  { value: 'markdown', label: 'Markdown-Anleitung (Phase 3)' },
  { value: 'iframe', label: 'Iframe (Phase 3)' },
  { value: 'http-table', label: 'HTTP-Tabelle (Phase 3)' },
  { value: 'http-stats-grid', label: 'HTTP-Stats-Grid (Phase 3)' },
  { value: 'rcon-actions', label: 'RCON-Buttons (Phase 3)' },
  { value: 'form-action', label: 'Form-Action (Phase 3)' },
  { value: 'file-view', label: 'Datei-Viewer (Phase 3)' },
];

const ALL_OPTIONS = [...BUILTIN_OPTIONS, ...DATA_OPTIONS];

function suggestKey(type: string, taken: Set<string>): string {
  const base = type.replace(/^builtin:/, '').replace(/[^a-z0-9_-]/g, '-');
  let candidate = base;
  let i = 2;
  while (taken.has(candidate)) {
    candidate = `${base}-${i++}`;
  }
  return candidate;
}

export default function BuilderTabs({ draft, setDraft }: Props) {
  const tabs = draft.tabs;

  function update(i: number, patch: Partial<DraftTemplate['tabs'][number]>) {
    const next = [...tabs];
    next[i] = { ...next[i], ...patch };
    setDraft({ ...draft, tabs: next });
  }
  function remove(i: number) {
    setDraft({ ...draft, tabs: tabs.filter((_, j) => j !== i) });
  }
  function move(i: number, dir: -1 | 1) {
    const j = i + dir;
    if (j < 0 || j >= tabs.length) return;
    const next = [...tabs];
    [next[i], next[j]] = [next[j], next[i]];
    setDraft({ ...draft, tabs: next });
  }
  function add() {
    const taken = new Set(tabs.map((t) => t.key));
    const newType = 'builtin:files';
    const key = suggestKey(newType, taken);
    setDraft({
      ...draft,
      tabs: [...tabs, { key, label: 'Neuer Tab', type: newType }],
    });
  }

  return (
    <div className="builder-form">
      <div className="builder-list-head">
        <div>
          <h3>Tab-Reihenfolge</h3>
          <p className="muted">Reihenfolge bestimmt die Tab-Bar im Service-Detail. Built-in-Typen nutzen die vorhandenen Komponenten. Daten-Typen greifen ab Phase 3.</p>
        </div>
        <button className="btn btn-secondary btn-sm" onClick={add}>
          <Plus size={14} /> Tab
        </button>
      </div>

      {tabs.length === 0 && <p className="muted">Noch keine Tabs.</p>}

      <div className="builder-tab-list">
        {tabs.map((t, i) => (
          <div key={i} className="builder-tab-row">
            <div className="builder-tab-handle">
              <button className="icon-btn" title="Hoch" onClick={() => move(i, -1)} disabled={i === 0}>
                <ChevronUp size={14} />
              </button>
              <button className="icon-btn" title="Runter" onClick={() => move(i, 1)} disabled={i === tabs.length - 1}>
                <ChevronDown size={14} />
              </button>
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label className="muted">Key</label>
              <input
                type="text"
                value={t.key}
                onChange={(e) => update(i, { key: e.target.value })}
              />
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label className="muted">Label</label>
              <input
                type="text"
                value={t.label}
                onChange={(e) => update(i, { label: e.target.value })}
              />
            </div>
            <div className="form-group" style={{ flex: 2 }}>
              <label className="muted">Typ</label>
              <select
                value={t.type}
                onChange={(e) => update(i, { type: e.target.value })}
              >
                {ALL_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </div>
            <button className="icon-btn" title="Entfernen" onClick={() => remove(i)}>
              <X size={14} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
