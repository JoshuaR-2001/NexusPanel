import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Check, Loader } from 'lucide-react';
import { BASE_DOMAIN } from '../../config';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { OrgRegion, Template, TemplateCard } from '../../types';
import './Templates.css';

/**
 * Server-Bestellformular auf Basis von legacy YAML-Templates.
 * Schritte: Name/Org -> Ressourcen -> Config Fields -> Subdomain & Bestaetigung
 */
export default function CreateServer() {
  const { slug } = useParams<{ slug: string }>();
  const navigate = useNavigate();
  const { orgs, currentOrg } = useOrg();
  const [step, setStep] = useState(1);
  const [template, setTemplate] = useState<any | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');

  const [serverName, setServerName] = useState('');
  const [orgId, setOrgId] = useState<number>(currentOrg?.id ?? 0);
  const [cpuLimit, setCpuLimit] = useState(1);
  const [ramLimit, setRamLimit] = useState(2048);
  // Multi-Node: Regionen, die diese Org nutzen darf. Bei genau einer bleibt
  // die Auswahl unsichtbar — dann ist alles wie vor dem Multi-Node-Umbau.
  const [regions, setRegions] = useState<OrgRegion[]>([]);
  const [regionId, setRegionId] = useState<number | null>(null);
  const [subdomain, setSubdomain] = useState('');
  const [domainAvailable, setDomainAvailable] = useState<boolean | null>(null);
  const [domainChecking, setDomainChecking] = useState(false);
  const [domainHint, setDomainHint] = useState('');
  const [resolvedDomain, setResolvedDomain] = useState('');
  const [fieldValues, setFieldValues] = useState<Record<string, unknown>>({});

  useEffect(() => {
    async function load() {
      if (currentOrg && orgId === 0) setOrgId(currentOrg.id);
      let tpl: any | null = null;
      try {
        // Die Listen sind schlank (nur Kartenfelder): Vorlage dort wie bisher
        // heraussuchen, die Einzelheiten (config_fields) per Einzelabruf holen.
        let card: TemplateCard | null;
        if (currentOrg) {
          const list = await api.get<TemplateCard[]>(`/api/orgs/${currentOrg.id}/templates`);
          card = list.find((t) => t.slug === slug) ?? null;
        } else {
          const list = await api.get<TemplateCard[]>(`/api/templates`);
          card = list.find((t) => t.slug === slug && t.scope === 'global') ?? null;
        }
        if (card) {
          tpl = currentOrg && card.scope === 'org' && card.id !== null
            ? await api.get<Template>(`/api/orgs/${currentOrg.id}/templates/${card.id}`)
            : await api.get<Template>(`/api/templates/${encodeURIComponent(card.slug)}`);
        }
      } catch {
        navigate('/templates');
        return;
      }
      if (!tpl) { navigate('/templates'); return; }
      setTemplate(tpl);
      const defaults: Record<string, unknown> = {};
      for (const f of tpl.config_fields || []) {
        if (f.default !== undefined) defaults[f.key] = f.default;
      }
      setFieldValues(defaults);
      setServerName(`${tpl.name} Server`);
    }
    load();
  }, [slug, currentOrg]);

  useEffect(() => {
    if (!orgId) return;
    api
      .get<OrgRegion[]>(`/api/orgs/${orgId}/regions`, { silent: true })
      .then((list) => {
        setRegions(list);
        const preferred = list.find((r) => r.is_default && r.available) ?? list.find((r) => r.available) ?? list[0];
        setRegionId(preferred ? preferred.id : null);
      })
      .catch(() => { setRegions([]); setRegionId(null); });
  }, [orgId]);

  async function checkSubdomain(value: string) {
    setSubdomain(value);
    setDomainAvailable(null);
    setDomainHint('');
    setResolvedDomain('');
    if (!value.trim()) return;
    setDomainChecking(true);
    try {
      const res = await api.get<{ available: boolean; domain: string | null; reason: string | null }>(
        `/api/orgs/${orgId}/servers/check-subdomain?subdomain=${encodeURIComponent(value)}`
      );
      setDomainAvailable(res.available);
      setResolvedDomain(res.domain ?? '');
      setDomainHint(res.reason ?? '');
    } catch {
      setDomainAvailable(null);
    } finally {
      setDomainChecking(false);
    }
  }

  async function handleCreate() {
    if (!template) return;
    setError('');
    setCreating(true);
    try {
      // Sonderfall python_runner — eigener Endpoint, kein game_config
      if (template.slug === 'python_runner') {
        const truthy = (v: unknown) => v === true || String(v).toLowerCase() === 'true';
        await api.post(`/api/orgs/${orgId}/runners`, {
          name: serverName,
          cpu_limit: cpuLimit,
          ram_limit_mb: ramLimit,
          entrypoint: String(fieldValues['ENTRYPOINT'] ?? 'main.py'),
          run_mode: String(fieldValues['RUN_MODE'] ?? 'daemon'),
          auto_restart: truthy(fieldValues['AUTO_RESTART'] ?? true),
          webhook_port: Number(fieldValues['WEBHOOK_PORT'] ?? 8000),
          pip_install: truthy(fieldValues['PIP_INSTALL'] ?? true),
          region_id: regionId,
        });
        navigate('/');
        return;
      }

      // Standard-Flow für Game-Server-Templates
      const gameConfig: Record<string, string> = {};
      for (const f of template.config_fields || []) {
        const val = fieldValues[f.key];
        if (val !== undefined && val !== null) {
          gameConfig[f.key] = String(val);
        }
      }
      await api.post(`/api/orgs/${orgId}/servers`, {
        name: serverName,
        template_name: template.slug,
        cpu_limit: cpuLimit,
        ram_limit_mb: ramLimit,
        domain: subdomain || null,
        game_config: gameConfig,
        region_id: regionId,
      });
      navigate('/');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Fehler beim Erstellen');
    } finally {
      setCreating(false);
    }
  }

  if (!template) return <div className="empty-state"><p>Laden...</p></div>;

  const isRunner = template.slug === 'python_runner';
  const installFields = (template.config_fields || []).filter((f: any) => f.type !== 'section_header');
  const hasInstallFields = installFields.length > 0;
  const totalSteps = hasInstallFields ? 4 : 3;

  return (
    <div style={{ maxWidth: 760 }}>
      <div className="page-header">
        <div>
          <h1>Server erstellen</h1>
          <p>{template.name} — Schritt {step} von {totalSteps}</p>
        </div>
      </div>

      <div className="wizard-progress">
        {Array.from({ length: totalSteps }, (_, i) => i + 1).map((s) => (
          <div key={s} className={`wizard-step ${s <= step ? 'active' : ''} ${s < step ? 'done' : ''}`}>
            {s < step ? <Check size={14} /> : s}
          </div>
        ))}
        <div className="wizard-line" style={{ width: `${((step - 1) / (totalSteps - 1)) * 100}%` }} />
      </div>

      {error && <div className="login-error" style={{ marginBottom: 16 }}>{error}</div>}

      <div className="wizard-card">
        {step === 1 && (
          <>
            <h2>Server-Name & Organisation</h2>
            <div className="form-group">
              <label>Servername</label>
              <input value={serverName} onChange={(e) => setServerName(e.target.value)} />
            </div>
            {orgs.length > 0 && (
              <div className="form-group">
                <label>Organisation</label>
                <select value={orgId} onChange={(e) => setOrgId(Number(e.target.value))}>
                  {orgs.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}
                </select>
              </div>
            )}
          </>
        )}

        {step === 2 && (
          <>
            <h2>Ressourcen</h2>
            <div className="form-group">
              <label>Region</label>
              {regions.length > 1 ? (
                <select value={regionId ?? ''} onChange={(e) => setRegionId(Number(e.target.value))}>
                  {regions.map((r) => {
                    const blocked = !r.available || (template.slug === 'python_runner' && !r.is_master);
                    return (
                      <option key={r.id} value={r.id} disabled={blocked}>
                        {r.name}{!r.available ? ' — derzeit nicht erreichbar' : blocked ? ' — für Python-Runner nicht verfügbar' : ''}
                      </option>
                    );
                  })}
                </select>
              ) : (
                <input value={regions[0]?.name ?? 'Keine Region freigegeben'} disabled readOnly />
              )}
              <small style={{ color: 'var(--txt-mut)' }}>
                {regions.length > 1
                  ? 'Wo der Server läuft. Ein späterer Umzug ist möglich.'
                  : regions.length === 1
                    ? 'Für diese Organisation ist nur diese Region freigegeben. Weitere Regionen gibt der Betreiber frei.'
                    : 'Ohne freigegebene Region kann kein Server erstellt werden — bitte an den Betreiber wenden.'}
              </small>
            </div>
            <div className="form-group">
              <label>CPU-Kerne</label>
              <select value={cpuLimit} onChange={(e) => setCpuLimit(Number(e.target.value))}>
                {[1, 2, 4, 8].map((n) => <option key={n} value={n}>{n} Kerne</option>)}
              </select>
            </div>
            <div className="form-group">
              <label>Arbeitsspeicher (MB)</label>
              <select value={ramLimit} onChange={(e) => setRamLimit(Number(e.target.value))}>
                {[1024, 2048, 4096, 8192, 16384].map((n) => (
                  <option key={n} value={n}>{(n / 1024).toFixed(0)} GB ({n} MB)</option>
                ))}
              </select>
            </div>
          </>
        )}

        {step === 3 && hasInstallFields && (
          <>
            <h2>Spiel-Konfiguration</h2>
            <div className="config-form">
              {installFields.map((f: any) => (
                <div key={f.key} className="form-group">
                  <label>{f.label}{f.validation?.required && <span className="required">*</span>}</label>
                  {f.type === 'select' && (
                    <select
                      value={String(fieldValues[f.key] ?? f.default ?? '')}
                      onChange={(e) => setFieldValues(prev => ({ ...prev, [f.key]: e.target.value }))}
                    >
                      {(f.options || []).map((opt: string) => (
                        <option key={opt} value={opt}>{opt}</option>
                      ))}
                    </select>
                  )}
                  {f.type === 'number' && (
                    <input
                      type="number"
                      value={fieldValues[f.key] ?? f.default ?? ''}
                      onChange={(e) => setFieldValues(prev => ({ ...prev, [f.key]: Number(e.target.value) }))}
                      min={f.validation?.min}
                      max={f.validation?.max}
                    />
                  )}
                  {(f.type === 'text' || f.type === 'password' || f.type === 'textarea') && (
                    <input
                      type={f.type}
                      value={fieldValues[f.key] ?? f.default ?? ''}
                      onChange={(e) => setFieldValues(prev => ({ ...prev, [f.key]: e.target.value }))}
                    />
                  )}
                  {f.help && <small className="help-text">{f.help}</small>}
                </div>
              ))}
            </div>
          </>
        )}

        {((step === 3 && !hasInstallFields) || step === 4) && (
          <>
            <h2>{isRunner ? 'Bestätigung' : 'Subdomain & Bestaetigung'}</h2>
            {!isRunner && (
              <div className="form-group">
                <label>Subdomain waehlen (optional)</label>
                <div className="subdomain-input">
                  <input
                    value={subdomain}
                    onChange={(e) => checkSubdomain(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))}
                    placeholder="meinserver"
                    style={{ borderRadius: '6px 0 0 6px', borderRight: 'none' }}
                  />
                  <span className="subdomain-suffix">.{BASE_DOMAIN}</span>
                </div>
                {domainChecking && <span className="subdomain-status checking">Pruefe...</span>}
                {!domainChecking && domainAvailable === true && (
                  <span className="subdomain-status available">{resolvedDomain} ist verfuegbar!</span>
                )}
                {!domainChecking && domainAvailable === false && (
                  <span className="subdomain-status taken">{domainHint}</span>
                )}
              </div>
            )}
            <div className="confirm-summary">
              <h3>Zusammenfassung</h3>
              <div className="summary-row"><span>Template</span><span>{template.name}</span></div>
              <div className="summary-row"><span>Name</span><span>{serverName}</span></div>
              <div className="summary-row"><span>CPU</span><span>{cpuLimit} Kerne</span></div>
              <div className="summary-row"><span>RAM</span><span>{ramLimit} MB</span></div>
              <div className="summary-row"><span>Region</span><span>{regions.find((r) => r.id === regionId)?.name ?? '—'}</span></div>
              <div className="summary-row">
                <span>Adresse</span>
                <span>
                  {isRunner
                    ? `<random>.<servicename>.${BASE_DOMAIN} (auto)`
                    : (resolvedDomain || 'Wird automatisch vergeben')}
                </span>
              </div>
            </div>
            {isRunner && (
              <div style={{ marginTop: 12, padding: 10, background: 'var(--surface-hi)', borderRadius: 4, fontSize: 12, color: 'var(--txt-mut)' }}>
                Nach dem Erstellen lege im Tab „Code" deine Scripte an (z.B. <code>main.py</code>),
                pflege ENV-Variablen im Tab „Env" und passe Entrypoint/Modus im Tab „Config" an.
                Mit „Apply &amp; Restart" startet der Container.
              </div>
            )}
          </>
        )}
      </div>

      <div className="wizard-nav">
        {step > 1 ? (
          <button className="btn btn-secondary" onClick={() => setStep(step - 1)}>
            <ArrowLeft size={16} /> Zurueck
          </button>
        ) : (
          <button className="btn btn-secondary" onClick={() => navigate('/templates')}>
            <ArrowLeft size={16} /> Abbrechen
          </button>
        )}
        {step < totalSteps ? (
          <button className="btn btn-primary" onClick={() => setStep(step + 1)}>
            Weiter <ArrowRight size={16} />
          </button>
        ) : (
          <button className="btn btn-primary" onClick={handleCreate} disabled={creating}>
            {creating ? <><Loader size={16} className="spin" /> Erstelle...</> : <><Check size={16} /> Server erstellen</>}
          </button>
        )}
      </div>
    </div>
  );
}
