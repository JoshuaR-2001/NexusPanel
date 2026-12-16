import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Save } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import { useOrg } from '../../../context/OrgContext';
import type { Template } from '../../../types';
import BuilderBasics from './sections/BuilderBasics';
import BuilderContainer from './sections/BuilderContainer';
import BuilderTabs from './sections/BuilderTabs';
import './Builder.css';

type Step = 'basics' | 'container' | 'tabs';

export interface DraftTemplate {
  slug: string;
  name: string;
  description: string;
  category: string;
  icon: string;
  visibility: 'private' | 'public';
  beta: boolean;
  image: string;
  routing: 'tcp' | 'udp' | 'http';
  default_port: number | '';
  ports: Array<{ container: number; protocol: 'tcp' | 'udp'; description?: string }>;
  environment: Array<{ key: string; value: string }>;
  config_fields: Array<{ key: string; label: string; type: 'text' | 'number' | 'select'; default?: string; options?: string[]; group?: string }>;
  files_root: string;
  command_template: string;
  run_mode: 'daemon' | 'oneshot' | 'attach' | '';
  tabs: Array<{ key: string; label: string; type: string; config?: Record<string, unknown>; enabled?: boolean }>;
  /**
   * Befehlskanal. `protocol` waehlt das Verfahren:
   *   source — binaeres Source-RCON (Minecraft, Factorio, Palworld, ARK)
   *   http   — beliebige HTTP-Admin-API
   *   stdin  — Eingabe direkt in den Spielprozess (Server ohne RCON)
   * Die Bloecke `http`/`stdin` werden nur fuer das jeweilige Protokoll
   * mitgeschickt.
   */
  rcon: {
    enabled: boolean;
    protocol: 'source' | 'http' | 'stdin';
    port: number | '';
    password_env: string;
    list_command: string;
    parse_regex: string;
    /** Nicht im Formular, aber beim Speichern zu bewahren (z. B. palworld_csv). */
    list_format?: string;
    http: {
      method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
      scheme: 'http' | 'https';
      path: string;
      headers: Array<{ key: string; value: string }>;
      body: string;
      response_path: string;
    };
    stdin: { read_logs: boolean; wait_seconds: number | ''; tail: number | '' };
  };
}

const EMPTY: DraftTemplate = {
  slug: '',
  name: '',
  description: '',
  category: '',
  icon: '',
  visibility: 'private',
  beta: false,
  image: '',
  routing: 'tcp',
  default_port: '',
  ports: [],
  environment: [],
  config_fields: [],
  files_root: '',
  command_template: '',
  run_mode: '',
  tabs: [
    { key: 'overview', label: 'Übersicht', type: 'builtin:overview' },
    { key: 'stats', label: 'Monitoring', type: 'builtin:stats' },
    { key: 'console', label: 'Console', type: 'builtin:console' },
    { key: 'logs', label: 'Logs', type: 'builtin:logs' },
    { key: 'files', label: 'Dateien', type: 'builtin:files' },
    { key: 'backups', label: 'Backups', type: 'builtin:backups' },
    { key: 'config', label: 'Konfiguration', type: 'builtin:config' },
  ],
  rcon: {
    enabled: false,
    protocol: 'source',
    port: 25575,
    password_env: 'RCON_PASSWORD',
    list_command: '',
    parse_regex: '',
    http: {
      method: 'POST',
      scheme: 'http',
      path: '',
      headers: [],
      body: '',
      response_path: '',
    },
    stdin: { read_logs: true, wait_seconds: 1, tail: 40 },
  },
};

export default function BuilderForm() {
  const { templateId } = useParams<{ templateId: string }>();
  const isEdit = templateId !== 'new' && templateId !== undefined;
  const navigate = useNavigate();
  const { currentOrg } = useOrg();

  const [step, setStep] = useState<Step>('basics');
  const [draft, setDraft] = useState<DraftTemplate>(EMPTY);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(isEdit);

  useEffect(() => {
    if (!isEdit || !currentOrg) {
      setLoading(false);
      return;
    }
    api.get<Template>(`/api/orgs/${currentOrg.id}/templates/${templateId}`)
      .then((t) => setDraft(templateToDraft(t)))
      .catch(() => navigate('/templates/builder'))
      .finally(() => setLoading(false));
  }, [isEdit, templateId, currentOrg?.id]);

  const errors = useMemo(() => validate(draft, isEdit), [draft, isEdit]);
  const valid = errors.length === 0;

  async function save() {
    if (!currentOrg || !valid) return;
    setSaving(true);
    try {
      const payload = draftToPayload(draft, isEdit);
      if (isEdit) {
        await api.put(`/api/orgs/${currentOrg.id}/templates/${templateId}`, payload);
        showToast('Template aktualisiert', 'success');
      } else {
        await api.post(`/api/orgs/${currentOrg.id}/templates`, payload);
        showToast('Template angelegt', 'success');
      }
      navigate('/templates/builder');
    } catch {
      /* Toast vom API-Client */
    } finally {
      setSaving(false);
    }
  }

  if (!currentOrg) {
    return <div className="empty-state"><p>Bitte zuerst eine Organisation auswählen.</p></div>;
  }
  if (loading) {
    return <div className="section"><div className="empty-state"><p>Laden…</p></div></div>;
  }

  const stepLabels: Record<Step, string> = {
    basics: '1 · Basis',
    container: '2 · Container',
    tabs: '3 · GUI',
  };

  return (
    <div style={{ maxWidth: 1000 }}>
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button className="btn btn-secondary btn-sm" onClick={() => navigate('/templates/builder')}>
            <ArrowLeft size={14} /> Zurück
          </button>
          <div>
            <h1>{isEdit ? 'Template bearbeiten' : 'Neues Template'}</h1>
            <p>Service-Definition und GUI für eigene Server-Vorlagen.</p>
          </div>
        </div>
        <button className="btn btn-primary" onClick={save} disabled={!valid || saving}>
          <Save size={16} /> {saving ? 'Speichern…' : 'Speichern'}
        </button>
      </div>

      <div className="builder-tabs">
        {(['basics', 'container', 'tabs'] as Step[]).map((s) => (
          <button
            key={s}
            className={`builder-tab-btn ${step === s ? 'active' : ''}`}
            onClick={() => setStep(s)}
          >
            {stepLabels[s]}
          </button>
        ))}
      </div>

      <div className="section">
        {step === 'basics' && <BuilderBasics draft={draft} setDraft={setDraft} isEdit={isEdit} />}
        {step === 'container' && <BuilderContainer draft={draft} setDraft={setDraft} />}
        {step === 'tabs' && <BuilderTabs draft={draft} setDraft={setDraft} />}
      </div>

      {!valid && (
        <div className="section" style={{ borderColor: 'var(--err)' }}>
          <strong>Bitte beheben:</strong>
          <ul style={{ margin: '8px 0 0 16px' }}>
            {errors.map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────

function templateToDraft(t: Template): DraftTemplate {
  return {
    slug: t.slug,
    name: t.name,
    description: t.description || '',
    category: t.category || '',
    icon: t.icon || '',
    visibility: t.visibility === 'public' ? 'public' : 'private',
    beta: t.beta,
    image: t.image,
    routing: t.routing,
    default_port: t.default_port ?? '',
    // Unbekannte Port-Felder (bind, match_host_env) durchreichen: Das PUT ersetzt
    // die Liste komplett — ohne das Spread gingen sie bei jedem Speichern verloren.
    ports: (t.ports || []).map((p) => ({
      ...p,
      container: Number(p.container),
      protocol: (p.protocol === 'udp' ? 'udp' : 'tcp'),
      description: p.description,
    })),
    environment: Object.entries(t.environment || {}).map(([key, value]) => ({
      key,
      value: String(value ?? ''),
    })),
    config_fields: (t.config_fields || []).map((f) => ({
      key: f.key,
      label: f.label,
      type: f.type,
      default: f.default !== undefined && f.default !== null ? String(f.default) : '',
      options: f.options || [],
      group: f.group,
    })),
    files_root: t.files_root || '',
    command_template: t.command_template || '',
    run_mode: (t.run_mode as DraftTemplate['run_mode']) || '',
    tabs: t.tabs?.length ? t.tabs.map((tab) => ({ ...tab })) : EMPTY.tabs,
    rcon: toRconDraft(t.rcon),
  };
}

/**
 * Server-Antwort -> Draft. Ein Template gilt als "RCON aktiv", wenn es
 * einen Port hat (Source/HTTP) oder ausdruecklich stdin spricht — bei
 * stdin gibt es keinen Port.
 */
function toRconDraft(rcon: any): DraftTemplate['rcon'] {
  const protocol = (rcon?.protocol as DraftTemplate['rcon']['protocol']) || 'source';
  const enabled = Boolean(rcon && (rcon.port || protocol === 'stdin' || rcon.http?.path));
  if (!enabled) return { ...EMPTY.rcon, http: { ...EMPTY.rcon.http }, stdin: { ...EMPTY.rcon.stdin } };
  return {
    enabled: true,
    protocol,
    port: rcon.port ?? EMPTY.rcon.port,
    password_env: rcon.password_env || 'RCON_PASSWORD',
    list_command: rcon.list_command || '',
    parse_regex: rcon.parse_regex || '',
    list_format: rcon.list_format || undefined,
    http: {
      method: rcon.http?.method || 'POST',
      scheme: rcon.http?.scheme || 'http',
      path: rcon.http?.path || '',
      headers: Object.entries(rcon.http?.headers || {}).map(([key, value]) => ({
        key,
        value: String(value),
      })),
      body: rcon.http?.body || '',
      response_path: rcon.http?.response_path || '',
    },
    stdin: {
      read_logs: rcon.stdin?.read_logs !== false,
      wait_seconds: rcon.stdin?.wait_seconds ?? 1,
      tail: rcon.stdin?.tail ?? 40,
    },
  };
}

/** Draft -> API-Payload. Schickt nur den Block des gewaehlten Protokolls. */
function rconToPayload(r: DraftTemplate['rcon']): Record<string, unknown> | null {
  if (!r.enabled) return null;
  if (r.protocol !== 'stdin' && r.port === '') return null;

  const out: Record<string, unknown> = {
    protocol: r.protocol,
    password_env: r.password_env || 'RCON_PASSWORD',
  };
  // stdin braucht keinen Port; das Backend hat einen Default, den wir
  // hier nicht mit einem sinnlosen Wert ueberschreiben wollen.
  if (r.protocol !== 'stdin' && r.port !== '') out.port = Number(r.port);
  if (r.list_command.trim()) out.list_command = r.list_command.trim();
  if (r.parse_regex.trim()) out.parse_regex = r.parse_regex.trim();
  if (r.list_format) out.list_format = r.list_format;

  if (r.protocol === 'http') {
    const headers: Record<string, string> = {};
    for (const { key, value } of r.http.headers) {
      if (key.trim()) headers[key.trim()] = value;
    }
    out.http = {
      method: r.http.method,
      scheme: r.http.scheme,
      path: r.http.path,
      headers,
      body: r.http.body || null,
      response_path: r.http.response_path || null,
    };
  } else if (r.protocol === 'stdin') {
    out.stdin = {
      read_logs: r.stdin.read_logs,
      wait_seconds: r.stdin.wait_seconds === '' ? 1 : Number(r.stdin.wait_seconds),
      tail: r.stdin.tail === '' ? 40 : Number(r.stdin.tail),
    };
  }
  return out;
}

function draftToPayload(d: DraftTemplate, isEdit: boolean): Record<string, unknown> {
  const env: Record<string, string> = {};
  for (const { key, value } of d.environment) {
    if (key.trim()) env[key.trim()] = value;
  }
  const config_fields = d.config_fields.map((f) => {
    const out: Record<string, unknown> = { key: f.key, label: f.label, type: f.type };
    if (f.default !== undefined && f.default !== '') {
      out.default = f.type === 'number' ? Number(f.default) : f.default;
    }
    if (f.options && f.options.length) out.options = f.options;
    if (f.group) out.group = f.group;
    return out;
  });
  const base: Record<string, unknown> = {
    name: d.name,
    description: d.description,
    category: d.category || null,
    icon: d.icon || null,
    image: d.image,
    routing: d.routing,
    default_port: d.default_port === '' ? null : Number(d.default_port),
    ports: d.ports,
    environment: env,
    config_fields,
    files_root: d.files_root || null,
    command_template: d.command_template || null,
    run_mode: d.run_mode || null,
    tabs: d.tabs,
    // Beim Bearbeiten nicht mitschicken: Der Builder kennt keine Aktionen und
    // würde vorhandene sonst leeren (das PUT lässt fehlende Felder unverändert).
    ...(isEdit ? {} : { actions: [] }),
    rcon: rconToPayload(d.rcon),
    visibility: d.visibility,
    beta: d.beta,
  };
  if (!isEdit) base.slug = d.slug;
  return base;
}

function validate(d: DraftTemplate, isEdit: boolean): string[] {
  const errs: string[] = [];
  if (!isEdit && !/^[a-z0-9][a-z0-9_-]{2,99}$/.test(d.slug)) {
    errs.push('Slug: 3–100 Zeichen, nur a-z, 0-9, _ und -');
  }
  if (!d.name.trim()) errs.push('Name darf nicht leer sein.');
  if (!d.image.trim()) errs.push('Image darf nicht leer sein (z. B. `nginx:latest`).');
  if (d.tabs.length === 0) errs.push('Mindestens ein Tab erforderlich.');
  const tabKeys = new Set<string>();
  for (const t of d.tabs) {
    if (!t.key) { errs.push('Tab ohne Key gefunden.'); break; }
    if (tabKeys.has(t.key)) { errs.push(`Tab-Key '${t.key}' kommt doppelt vor.`); break; }
    tabKeys.add(t.key);
  }
  if (d.rcon.enabled) {
    // stdin schreibt in den laufenden Prozess — dafür gibt es keinen Port.
    if (d.rcon.protocol !== 'stdin') {
      const port = Number(d.rcon.port);
      if (!port || port < 1 || port > 65535) errs.push('RCON: Port muss zwischen 1 und 65535 liegen.');
    }
    if (!/^[A-Z][A-Z0-9_]*$/.test(d.rcon.password_env)) {
      errs.push('RCON: Passwort-ENV muss ein ENV-Name in GROSSBUCHSTABEN sein (z. B. RCON_PASSWORD).');
    }
    if (d.rcon.protocol === 'http' && !d.rcon.http.path.trim()) {
      errs.push('RCON (HTTP): Pfad darf nicht leer sein, z. B. /api/console.');
    }
    if (d.rcon.parse_regex.trim()) {
      try {
        new RegExp(d.rcon.parse_regex);
      } catch {
        errs.push('RCON: Der reguläre Ausdruck für die Spielerliste ist ungültig.');
      }
    }
  }
  return errs;
}
