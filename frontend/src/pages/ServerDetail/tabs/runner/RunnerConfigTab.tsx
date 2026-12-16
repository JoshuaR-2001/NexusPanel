import { useCallback, useEffect, useState } from 'react';
import { Save, Loader, ExternalLink, Copy, AlertCircle } from 'lucide-react';
import { api, showToast } from '../../../../api/client';

interface RunnerConfig {
  server_id: number;
  entrypoint: string;
  run_mode: string; // daemon | oneshot
  auto_restart: boolean;
  webhook_port: number;
  pip_install: boolean;
  webhook_subdomain_token: string;
  webhook_url: string;
}

interface Props {
  orgId: string;
  serverId: string;
}

export default function RunnerConfigTab({ orgId, serverId }: Props) {
  const [config, setConfig] = useState<RunnerConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [portChanged, setPortChanged] = useState(false);

  // Lokaler Edit-State
  const [entrypoint, setEntrypoint] = useState('main.py');
  const [runMode, setRunMode] = useState<'daemon' | 'oneshot'>('daemon');
  const [autoRestart, setAutoRestart] = useState(true);
  const [webhookPort, setWebhookPort] = useState(8000);
  const [pipInstall, setPipInstall] = useState(true);

  const base = `/api/orgs/${orgId}/servers/${serverId}/runner`;

  const loadConfig = useCallback(async () => {
    setLoading(true);
    try {
      const c = await api.get<RunnerConfig>(`${base}/config`);
      setConfig(c);
      setEntrypoint(c.entrypoint);
      setRunMode(c.run_mode === 'oneshot' ? 'oneshot' : 'daemon');
      setAutoRestart(c.auto_restart);
      setWebhookPort(c.webhook_port);
      setPipInstall(c.pip_install);
      setDirty(false);
      setPortChanged(false);
    } catch {
      /* Toast */
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => { loadConfig(); }, [loadConfig]);

  function markDirty() { setDirty(true); }

  async function save() {
    setSaving(true);
    try {
      const updated = await api.put<RunnerConfig>(`${base}/config`, {
        entrypoint: entrypoint.trim(),
        run_mode: runMode,
        auto_restart: autoRestart,
        webhook_port: webhookPort,
        pip_install: pipInstall,
      });
      setConfig(updated);
      setDirty(false);
      showToast('Konfiguration gespeichert — wirksam nach „Neu erstellen“ (ein Neustart reicht nicht).', 'success');
    } catch {
      /* Toast */
    } finally {
      setSaving(false);
    }
  }

  function copyUrl() {
    if (!config?.webhook_url) return;
    navigator.clipboard.writeText(config.webhook_url).then(
      () => showToast('URL kopiert', 'success'),
      () => showToast('Kopieren fehlgeschlagen', 'error'),
    );
  }

  if (loading || !config) {
    return <div className="empty-state"><Loader className="spin" size={20} /><p>Konfiguration wird geladen…</p></div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, maxWidth: 720 }}>
      {/* Webhook-URL */}
      <div className="info-full">
        <h3>Webhook-URL</h3>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 12px', background: 'var(--surface)', border: '1px solid var(--line)', borderRadius: 6 }}>
          <code style={{ flex: 1, fontFamily: 'var(--mono)', fontSize: 13, wordBreak: 'break-all' }}>
            {config.webhook_url || '— keine Domain gesetzt —'}
          </code>
          <button className="icon-btn" title="URL kopieren" onClick={copyUrl} disabled={!config.webhook_url}>
            <Copy size={14} />
          </button>
          {config.webhook_url && (
            <a className="icon-btn" title="Öffnen" href={config.webhook_url} target="_blank" rel="noopener noreferrer">
              <ExternalLink size={14} />
            </a>
          )}
        </div>
        <small style={{ color: 'var(--txt-mut)', fontSize: 12 }}>
          Subdomain-Token: <code>{config.webhook_subdomain_token}</code> (fest, wird beim Anlegen vergeben)
        </small>
      </div>

      {/* Ausführung */}
      <div className="info-full">
        <h3>Ausführung</h3>
        <div className="form-group">
          <label>Haupt-Datei (Entrypoint)</label>
          <input
            value={entrypoint}
            onChange={(e) => { setEntrypoint(e.target.value); markDirty(); }}
            placeholder="main.py"
            style={{ fontFamily: 'var(--mono)' }}
          />
          <small className="help-text">Wird beim Start mit <code>python -u /app/{entrypoint || '...'}</code> ausgeführt.</small>
        </div>

        <div className="form-group">
          <label>Ausführungsmodus</label>
          <select value={runMode} onChange={(e) => { setRunMode(e.target.value as 'daemon' | 'oneshot'); markDirty(); }}>
            <option value="daemon">Daemon (läuft dauerhaft)</option>
            <option value="oneshot">One-Shot (einmalig ausführen)</option>
          </select>
        </div>

        {runMode === 'daemon' && (
          <div className="form-group">
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={autoRestart}
                onChange={(e) => { setAutoRestart(e.target.checked); markDirty(); }}
              />
              Bei Crash automatisch neu starten
            </label>
          </div>
        )}
      </div>

      {/* Netzwerk */}
      <div className="info-full">
        <h3>Netzwerk</h3>
        <div className="form-group">
          <label>Webhook-Port (intern)</label>
          <input
            type="number"
            value={webhookPort}
            min={1}
            max={65535}
            onChange={(e) => {
              setWebhookPort(Number(e.target.value));
              setPortChanged(Number(e.target.value) !== config.webhook_port);
              markDirty();
            }}
          />
          {portChanged && (
            <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 6, padding: 8, background: 'var(--surface-hi)', borderRadius: 4, fontSize: 12, color: 'var(--txt-mut)' }}>
              <AlertCircle size={14} />
              Port-Änderung wirkt erst nach „Neu erstellen“ (Übersicht).
            </div>
          )}
          <small className="help-text">Traefik routet die Webhook-Subdomain auf diesen Port im Container.</small>
        </div>
      </div>

      {/* Pakete */}
      <div className="info-full">
        <h3>Pakete</h3>
        <div className="form-group">
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={pipInstall}
              onChange={(e) => { setPipInstall(e.target.checked); markDirty(); }}
            />
            <code>requirements.txt</code> beim Start automatisch installieren
          </label>
          <small className="help-text">
            Lege im Tab „Code" eine Datei <code>requirements.txt</code> an — sie wird vor dem Entrypoint
            via <code>pip install</code> verarbeitet (Cache unter <code>/app/.cache/pip</code>).
          </small>
        </div>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
        <button className="btn btn-primary" onClick={save} disabled={!dirty || saving}>
          <Save size={14} /> {saving ? 'Speichere…' : 'Speichern'}
        </button>
      </div>
    </div>
  );
}
