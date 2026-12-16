import { useEffect, useRef, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, Play, Square, RotateCw, Trash2, Cpu, MemoryStick, Clock, Globe, Pencil, Check, X, Upload, Truck } from 'lucide-react';
import { BASE_DOMAIN } from '../../config';
import { api, ApiError, showToast } from '../../api/client';
import { useLiveTopic } from '../../context/EventsContext';
import { buildConnectionAddress } from '../../utils/connectionAddress';
import type { Server, Template, TemplateTab } from '../../types';
import { isUp, serverActions, statusInfo } from '../../utils/serverStatus';
import { MigrateServerModal, TransferServerModal } from '../../components/ServerMove/ServerMoveModals';
import ConsoleTab from './tabs/ConsoleTab';
import LogsTab from './tabs/LogsTab';
import PlayersTab from './tabs/PlayersTab';
import StatsTab from './tabs/StatsTab';
import ConfigTab from './tabs/ConfigTab';
import FilesTab from './tabs/FilesTab';
import BackupsTab from './tabs/BackupsTab';
import SchedulesTab from './tabs/SchedulesTab';
import SeModsTab from './tabs/SeModsTab';
import McModsTab from './tabs/McModsTab';
import McModpacksTab from './tabs/McModpacksTab';
import CodeTab from './tabs/runner/CodeTab';
import EnvTab from './tabs/runner/EnvTab';
import RunnerConfigTab from './tabs/runner/RunnerConfigTab';
import './ServerDetail.css';

// Fallback-Tab-Listen für Templates ohne ``tabs``-Pflege.
// Identisch zum Verhalten vor Phase 1 (ADR 0002) — nichts ändert sich
// für Bestand, sobald der Seed durchgelaufen ist, kommt die Liste aus
// dem Template selbst.
const FALLBACK_TABS_RUNNER: TemplateTab[] = [
  { key: 'overview', label: 'Übersicht', type: 'builtin:overview' },
  { key: 'stats', label: 'Monitoring', type: 'builtin:stats' },
  { key: 'console', label: 'Console', type: 'builtin:console' },
  { key: 'logs', label: 'Logs', type: 'builtin:logs' },
  { key: 'files', label: 'Dateien', type: 'builtin:files' },
  { key: 'backups', label: 'Backups', type: 'builtin:backups' },
  { key: 'code', label: 'Code', type: 'builtin:code' },
  { key: 'env', label: 'Env', type: 'builtin:env' },
  { key: 'runner_config', label: 'Config', type: 'builtin:runner-config' },
];

const FALLBACK_TABS_GAME: TemplateTab[] = [
  { key: 'overview', label: 'Übersicht', type: 'builtin:overview' },
  { key: 'stats', label: 'Monitoring', type: 'builtin:stats' },
  { key: 'console', label: 'Console', type: 'builtin:console' },
  { key: 'logs', label: 'Logs', type: 'builtin:logs' },
  { key: 'players', label: 'Spieler', type: 'builtin:players' },
  { key: 'files', label: 'Dateien', type: 'builtin:files' },
  { key: 'backups', label: 'Backups', type: 'builtin:backups' },
  { key: 'config', label: 'Konfiguration', type: 'builtin:config' },
];

interface MigrationProgress {
  step: string;
  percent: number;
  index?: number;
  total?: number;
  bytes_done?: number;
  bytes_total?: number | null;
}

/** Schrittfolge eines Umzugs (Ereignis `server.migration`). */
const MIGRATION_STEPS: { key: string; label: string }[] = [
  { key: 'stopping', label: 'Stoppen' },
  { key: 'creating', label: 'Ziel vorbereiten' },
  { key: 'copying', label: 'Daten kopieren' },
  { key: 'verifying', label: 'Kopie prüfen' },
  { key: 'starting', label: 'Starten' },
];

function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(0)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** Fortschritt eines Umzugs: Balken, Schrittfolge und was gerade passiert. */
function MigrationBar({ progress }: { progress: MigrationProgress | null }) {
  const percent = Math.max(0, Math.min(100, progress?.percent ?? 0));
  const activeIndex = MIGRATION_STEPS.findIndex((s) => s.key === progress?.step);
  let detail = 'Stand wird geladen…';
  if (progress) {
    const part = progress.total && progress.total > 1 ? ` (Teil ${progress.index} von ${progress.total})` : '';
    if (progress.step === 'copying') {
      detail = `Daten werden kopiert${part}${progress.bytes_done ? ` — ${formatBytes(progress.bytes_done)} übertragen` : ''}.`;
    } else if (progress.step === 'verifying') {
      detail = `Kopie wird geprüft${part}${progress.bytes_done && progress.bytes_total ? ` — ${formatBytes(progress.bytes_done)} von ${formatBytes(progress.bytes_total)}` : ''}.`;
    } else if (progress.step === 'stopping') {
      detail = 'Server wird gestoppt.';
    } else if (progress.step === 'creating') {
      detail = 'Ziel wird vorbereitet.';
    } else if (progress.step === 'starting') {
      detail = 'Server wird am neuen Ort gestartet.';
    }
  }
  return (
    <div className="section migration-bar" role="status" aria-live="polite">
      <div className="migration-bar__head">
        <strong>Der Server zieht um</strong>
        <span className="migration-bar__percent">{Math.round(percent)} %</span>
      </div>
      <div
        className={`migration-bar__track${progress?.step === 'copying' ? ' migration-bar__track--busy' : ''}`}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(percent)}
        aria-label="Fortschritt des Umzugs"
      >
        <div className="migration-bar__fill" style={{ width: `${percent}%` }} />
      </div>
      <ol className="migration-bar__steps">
        {MIGRATION_STEPS.map((s, i) => (
          <li key={s.key} className={i < activeIndex ? 'is-done' : i === activeIndex ? 'is-active' : ''}>{s.label}</li>
        ))}
      </ol>
      <p className="migration-bar__detail">
        {detail} Der Server ist währenddessen aus und gesperrt; schlägt etwas fehl, bleibt er am alten Ort.
      </p>
    </div>
  );
}

// Eigener Schlüssel je Server: Beim Wechsel in der Seitenleiste baut die Seite
// komplett neu auf, statt Kopfzeile, Status und Knöpfe des alten Servers zu
// zeigen, während Aktionen schon an die neue ID gehen.
export default function ServerDetailRoute() {
  const { serverId } = useParams<{ serverId: string }>();
  return <ServerDetail key={serverId} />;
}

function ServerDetail() {
  const { orgId, serverId } = useParams<{ orgId: string; serverId: string }>();
  const navigate = useNavigate();
  const [server, setServer] = useState<Server | null>(null);
  const [template, setTemplate] = useState<Template | null>(null);
  // Name der zuletzt erfolgreich geladenen Vorlage: Nachladen des Servers holt
  // sie nur neu, wenn sich der Name ändert (oder der letzte Abruf scheiterte).
  const loadedTemplate = useRef<string | null>(null);
  const [tab, setTab] = useState<string>('overview');
  const [actionLoading, setActionLoading] = useState(false);
  const [editingDomain, setEditingDomain] = useState(false);
  const [newSubdomain, setNewSubdomain] = useState('');
  const [domainSaving, setDomainSaving] = useState(false);
  const [editingResources, setEditingResources] = useState(false);
  const [newCpuLimit, setNewCpuLimit] = useState(1);
  const [newRamLimit, setNewRamLimit] = useState(2048);
  const [resourcesSaving, setResourcesSaving] = useState(false);
  const [showTransferModal, setShowTransferModal] = useState(false);
  // Umzug in eine andere Region (Multi-Node)
  const [showMigrateModal, setShowMigrateModal] = useState(false);
  const [migration, setMigration] = useState<MigrationProgress | null>(null);
  const [location, setLocation] = useState<{ region_id: number; region_name: string; connect_host: string | null } | null>(null);
  // Zähler, nicht Flag: der `key` erzwingt bei jedem Wechsel einen Neuaufbau
  // des Elements, damit die CSS-Animation erneut läuft.
  const [statusPulse, setStatusPulse] = useState(0);

  useEffect(() => {
    loadServer().catch(console.error);
  }, [orgId, serverId]);

  // Live: Statuswechsel dieses Servers — egal ob aus dem Panel, von einem
  // anderen Mitglied oder durch einen Absturz.
  useLiveTopic(serverId ? `server:${serverId}` : null, (event) => {
    // `denied`: Recht weg oder Server übertragen — nachladen; 403/404 verlässt die Seite.
    if (event.type === 'resync' || event.type === 'denied') {
      loadServer().catch(console.error);
      return;
    }
    if (event.type === 'server.migration') {
      const data = event.data as unknown as MigrationProgress & { error?: string | null; note?: string | null };
      if (data.step === 'done') {
        setMigration(null);
        showToast(data.note ? `Umzug abgeschlossen. ${data.note}` : 'Umzug abgeschlossen', data.note ? 'info' : 'success');
        loadServer().catch(console.error);
      } else if (data.step === 'failed') {
        setMigration(null);
        showToast(`Umzug fehlgeschlagen — der Server liegt unverändert am alten Ort.${data.error ? ` (${data.error})` : ''}${data.note ? ` ${data.note}` : ''}`, 'error');
        loadServer().catch(console.error);
      } else {
        setMigration(data);
        setServer((prev) => (prev && prev.status !== 'migrating' ? { ...prev, status: 'migrating' } : prev));
      }
      return;
    }
    // Neu erstellt, umbenannt, Limits/Adresse geändert, übertragen: alles neu
    // laden — vor allem die Container-ID, an der Konsole und Logs hängen.
    if (event.type === 'server.updated' || event.type === 'server.created') {
      loadServer().catch(console.error);
      return;
    }
    if (event.type === 'server.deleted') {
      showToast('Dieser Server wurde gelöscht oder in eine andere Organisation übertragen.', 'info');
      navigate('/');
      return;
    }
    if (event.type !== 'server.status') return;

    const { status, container_id: containerId } = event.data as { status: Server['status']; container_id?: string | null };
    // Meldet das Ereignis eine andere Container-ID, ist unser Stand veraltet.
    // Außerhalb des Updaters: der darf keine Nebenwirkungen haben (StrictMode ruft ihn doppelt).
    if (containerId && server?.container_id && containerId !== server.container_id) {
      loadServer().catch(console.error);
    }
    setServer((prev) => (prev ? { ...prev, status } : prev));
    // Kurzer Puls an der Statuskachel, damit der Wechsel nicht lautlos
    // durchrutscht.
    setStatusPulse((value) => value + 1);
  });

  // Seite mitten in einem Umzug geöffnet: aktuellen Stand holen, statt bis zum
  // nächsten Ereignis nichts zu zeigen.
  const isMigrating = server?.status === 'migrating';
  useEffect(() => {
    if (!isMigrating || !orgId || !serverId) return;
    api
      .get<MigrationProgress & { active: boolean }>(`/api/orgs/${orgId}/servers/${serverId}/migration`, { silent: true })
      .then((p) => { if (p.active && p.step) setMigration((prev) => prev ?? p); })
      .catch(() => undefined);
  }, [isMigrating, orgId, serverId]);

  async function loadServer() {
    try {
      const s = await api.get<Server>(`/api/orgs/${orgId}/servers/${serverId}`);
      setServer(s);
      // Template laden — bestimmt Tab-Liste & weitere GUI-Optionen.
      // Fehler werden bewusst ignoriert: Fallback (FALLBACK_TABS_*) greift,
      // bis das Template wieder erreichbar ist.
      if (loadedTemplate.current !== s.template_name) {
        try {
          const t = await api.get<Template>(`/api/templates/${s.template_name}`);
          setTemplate(t);
          loadedTemplate.current = s.template_name;
        } catch {
          setTemplate(null);
        }
      }
    } catch (error) {
      // Nur wenn der Server weg ist bzw. das Recht fehlt. 502/Timeout (Backend
      // startet neu) lässt die Seite stehen; der Reconnect lädt nach.
      if (error instanceof ApiError && (error.status === 404 || error.status === 403)) navigate('/');
    }
  }

  async function doAction(action: string) {
    setActionLoading(true);
    try {
      const s = await api.post<Server>(`/api/orgs/${orgId}/servers/${serverId}/action`, { action });
      setServer(s);
    } catch { /* Fehler ignorieren */ }
    finally { setActionLoading(false); }
  }

  function startEditDomain() {
    // Subdomain-Teil aus voller Domain extrahieren
    const current = server?.domain ?? '';
    const sub = current.endsWith(`.${BASE_DOMAIN}`) ? current.slice(0, -BASE_DOMAIN.length - 1) : current;
    setNewSubdomain(sub);
    setEditingDomain(true);
  }

  async function saveDomain() {
    setDomainSaving(true);
    try {
      const s = await api.put<Server>(`/api/orgs/${orgId}/servers/${serverId}`, {
        domain: newSubdomain || null,
      });
      setServer(s);
      setEditingDomain(false);
      // Die Adresse steckt auch in den Labels des Containers — die ändert erst ein Neuaufbau.
      showToast('Adresse gespeichert. Vollständig wirksam erst nach „Neu erstellen“ — bis dahin kann noch die alte Adresse gelten.', 'info');
    } catch { /* Toast vom API-Client */ }
    finally { setDomainSaving(false); }
  }

  function startEditResources(): void {
    if (!server) return;
    setNewCpuLimit(server.cpu_limit);
    setNewRamLimit(server.ram_limit_mb);
    setEditingResources(true);
  }

  async function saveResources() {
    setResourcesSaving(true);
    try {
      const s = await api.put<Server>(`/api/orgs/${orgId}/servers/${serverId}`, {
        cpu_limit: newCpuLimit,
        ram_limit_mb: newRamLimit,
      });
      setServer(s);
      setEditingResources(false);
      showToast('Ressourcen aktualisiert. Container wird neu erstellt...', 'success');
      // Ressourcen-Änderungen erfordern Recreate, um wirksam zu werden
      await doRecreate();
    } catch { /* Toast vom API-Client */ }
    finally { setResourcesSaving(false); }
  }

  async function doRecreate() {
    setActionLoading(true);
    try {
      const s = await api.post<Server>(`/api/orgs/${orgId}/servers/${serverId}/recreate`, {});
      setServer(s);
      showToast('Container neu erstellt', 'success');
    } catch { /* Toast vom API-Client */ }
    finally { setActionLoading(false); }
  }

  async function doDelete() {
    if (!confirm('Server wirklich löschen? Diese Aktion kann nicht rückgängig gemacht werden.')) return;
    try {
      await api.delete(`/api/orgs/${orgId}/servers/${serverId}`);
      navigate('/');
    } catch { /* Fehler ignorieren */ }
  }

  // Standort: Region + Adresse des Rechners, auf dem der Server läuft. Nur
  // beim Öffnen und nach einem Umzug laden (Ende von `migrating`), nicht bei
  // jedem Statuswechsel.
  useEffect(() => {
    if (!orgId || !serverId || isMigrating) return;
    api
      .get<{ region_id: number; region_name: string; connect_host: string | null }>(
        `/api/orgs/${orgId}/servers/${serverId}/location`, { silent: true },
      )
      .then(setLocation)
      .catch(() => setLocation(null));
  }, [orgId, serverId, isMigrating]);

  if (!server) return <div className="empty-state"><p>Laden...</p></div>;

  const actions = serverActions(server.status);

  const isRunner = server.template_name === 'python_runner';

  // Tab-Liste datengetrieben aus Template (ADR 0002, Phase 1).
  // Fallback auf hartgecodete Default-Liste, solange Template noch nicht
  // geladen ist oder keine ``tabs`` definiert hat.
  const fallbackTabs = isRunner ? FALLBACK_TABS_RUNNER : FALLBACK_TABS_GAME;
  const templateTabs: TemplateTab[] = template?.tabs?.length ? template.tabs : fallbackTabs;
  const tabs = templateTabs.filter((t) => t.enabled !== false);

  // Zeitplan-Tab immer anbieten — auch fuer Templates, deren Tab-Liste
  // vor diesem Feature geseedet wurde. Template-Autoren koennen ihn ueber
  // einen eigenen ``builtin:schedules``-Eintrag positionieren/deaktivieren.
  if (!templateTabs.some((t) => t.type === 'builtin:schedules')) {
    tabs.push({ key: 'schedules', label: 'Zeitpläne', type: 'builtin:schedules' });
  }

  // Falls die aktuell ausgewählte Tab-Key nicht (mehr) in der Liste ist,
  // aufs erste Element zurückspringen — verhindert ein leeres Tab-Panel.
  if (!tabs.some((t) => t.key === tab) && tabs.length > 0 && tab !== 'overview') {
    queueMicrotask(() => setTab(tabs[0].key));
  }

  function renderTab(t: TemplateTab) {
    switch (t.type) {
      case 'builtin:overview':
        return null; // Overview wird unten als JSX-Block gerendert
      case 'builtin:stats':
        return <StatsTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:console':
        return <ConsoleTab key={`console-${server!.container_id}`} serverId={serverId!} containerId={server!.container_id} running={isUp(server!.status)} />;
      case 'builtin:logs':
        return <LogsTab key={`logs-${server!.container_id}-${isUp(server!.status)}`} orgId={orgId!} serverId={serverId!} containerId={server!.container_id} running={isUp(server!.status)} />;
      case 'builtin:players':
        return <PlayersTab orgId={orgId!} serverId={serverId!} templateName={server!.template_name} />;
      case 'builtin:files':
        return <FilesTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:backups':
        return <BackupsTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:schedules':
        return <SchedulesTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:se-mods':
        return <SeModsTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:mc-mods':
        return <McModsTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:mc-modpacks':
        return <McModpacksTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:config':
        return (
          <ConfigTab
            orgId={orgId!}
            serverId={serverId!}
            templateName={server!.template_name}
            initialGameConfig={server!.game_config}
            onUpdated={loadServer}
          />
        );
      case 'builtin:code':
        return <CodeTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:env':
        return <EnvTab orgId={orgId!} serverId={serverId!} />;
      case 'builtin:runner-config':
        return <RunnerConfigTab orgId={orgId!} serverId={serverId!} />;
      default:
        // Daten-Tab-Typen (player-list, http-table, …) folgen in Phase 3.
        return (
          <div className="empty-state">
            <p>Tab-Typ <code>{t.type}</code> ist in dieser Version noch nicht implementiert.</p>
          </div>
        );
    }
  }

  return (
    <div style={{ maxWidth: 1100 }}>
      {/* Header */}
      <div className="detail-header">
        <button className="btn btn-secondary btn-sm" onClick={() => navigate('/')}>
          <ArrowLeft size={14} /> Zurück
        </button>
        <div className="detail-title">
          <div
            key={`dot-${statusPulse}`}
            className={`status-dot${statusPulse > 0 ? ' status-dot--pulse' : ''}`}
            style={{ background: statusInfo(server.status).color }}
          />
          <h1>{server.name}</h1>
          <span key={`badge-${statusPulse}`} className="detail-badge">
            {statusInfo(server.status).label}
          </span>
        </div>
        <div className="detail-actions">
          {actions.start && (
            <button className="btn btn-primary btn-sm" onClick={() => doAction('start')} disabled={actionLoading}>
              <Play size={14} /> Starten
            </button>
          )}
          {actions.restart && (
            <button className="btn btn-secondary btn-sm" onClick={() => doAction('restart')} disabled={actionLoading}>
              <RotateCw size={14} /> Neustart
            </button>
          )}
          {actions.stop && (
            <button className="btn btn-danger btn-sm" onClick={() => doAction('stop')} disabled={actionLoading}>
              <Square size={14} /> Stoppen
            </button>
          )}
          <button className="btn btn-secondary btn-sm" onClick={doRecreate} disabled={actionLoading}>
            <RotateCw size={14} /> Neu erstellen
          </button>
          {server.template_name !== 'python_runner' && (
            <button className="btn btn-secondary btn-sm" onClick={() => setShowMigrateModal(true)} disabled={server.status === 'migrating'} title="In eine andere Region umziehen">
              <Truck size={14} /> Umziehen
            </button>
          )}
          <button className="btn btn-secondary btn-sm" onClick={() => setShowTransferModal(true)}>
            <Upload size={14} /> Übertragen
          </button>
          <button className="btn btn-danger-outline btn-sm" onClick={doDelete}>
            <Trash2 size={14} />
          </button>
        </div>
      </div>

      {/* Tabs - mit sofortigem Wechsel ohne Delay */}
      {/* Umzug: direkt unter den Aktionen, damit der Fortschritt sofort ins Auge fällt. */}
      {server.status === 'migrating' && <MigrationBar progress={migration} />}

      <div className="tab-bar">
        {tabs.map((t) => (
          <button
            key={t.key}
            className={`tab-item ${tab === t.key ? 'active' : ''}`}
            onClick={() => setTab(t.key)}
            style={{ cursor: 'pointer' }}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab-Inhalt */}
      <div className="tab-content">
        {tab === 'overview' && (
          <div className="overview-grid">
            <div className="info-card">
              <Cpu size={18} />
              <div>
                {editingResources ? (
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <select
                      value={newCpuLimit}
                      onChange={(e) => setNewCpuLimit(Number(e.target.value))}
                      style={{ fontSize: 'inherit', padding: '4px 8px', borderRadius: '4px' }}
                    >
                      {[1, 2, 4, 8, 16, 32].map((n) => <option key={n} value={n}>{n} Kerne</option>)}
                    </select>
                    <button className="icon-btn" title="Speichern" onClick={saveResources} disabled={resourcesSaving}>
                      <Check size={14} />
                    </button>
                    <button className="icon-btn" title="Abbrechen" onClick={() => setEditingResources(false)}>
                      <X size={14} />
                    </button>
                  </div>
                ) : (
                  <>
                    <span className="info-value">{server.cpu_limit} Kerne</span>
                    <span className="info-label">CPU-Limit</span>
                    <button className="icon-btn" title="Ressourcen ändern" onClick={startEditResources} style={{ marginLeft: 'auto' }}>
                      <Pencil size={14} />
                    </button>
                  </>
                )}
              </div>
            </div>
            <div className="info-card">
              <MemoryStick size={18} />
              <div>
                {editingResources ? (
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <select
                      value={newRamLimit}
                      onChange={(e) => setNewRamLimit(Number(e.target.value))}
                      style={{ fontSize: 'inherit', padding: '4px 8px', borderRadius: '4px' }}
                    >
                      {[1024, 2048, 4096, 8192, 16384, 32768].map((n) => (
                        <option key={n} value={n}>{(n / 1024).toFixed(0)} GB ({n} MB)</option>
                      ))}
                    </select>
                    <button className="icon-btn" title="Speichern" onClick={saveResources} disabled={resourcesSaving}>
                      <Check size={14} />
                    </button>
                    <button className="icon-btn" title="Abbrechen" onClick={() => setEditingResources(false)}>
                      <X size={14} />
                    </button>
                  </div>
                ) : (
                  <>
                    <span className="info-value">{server.ram_limit_mb} MB</span>
                    <span className="info-label">RAM-Limit</span>
                    <button className="icon-btn" title="Ressourcen ändern" onClick={startEditResources} style={{ marginLeft: 'auto' }}>
                      <Pencil size={14} />
                    </button>
                  </>
                )}
              </div>
            </div>
            <div className="info-card">
              <Clock size={18} />
              <div>
                <span className="info-value">{new Date(server.created_at).toLocaleDateString('de-DE')}</span>
                <span className="info-label">Erstellt am</span>
              </div>
            </div>
            <div className="info-card info-card-domain">
              <Globe size={18} />
              {editingDomain ? (
                <div className="domain-edit">
                  <div className="subdomain-input" style={{ flex: 1 }}>
                    <input
                      value={newSubdomain}
                      onChange={(e) => setNewSubdomain(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))}
                      placeholder="subdomain"
                      style={{ borderRadius: '6px 0 0 6px', borderRight: 'none', padding: '4px 8px', fontSize: 13 }}
                    />
                    <span className="subdomain-suffix" style={{ padding: '4px 8px', fontSize: 13 }}>.{BASE_DOMAIN}</span>
                  </div>
                  <button className="icon-btn" title="Speichern" onClick={saveDomain} disabled={domainSaving}>
                    <Check size={14} />
                  </button>
                  <button className="icon-btn" title="Abbrechen" onClick={() => setEditingDomain(false)}>
                    <X size={14} />
                  </button>
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1 }}>
                  <div>
                    <span className="info-value">{server.domain || 'Keine Domain'}</span>
                    <span className="info-label">Subdomain</span>
                  </div>
                  <button className="icon-btn" title="Domain ändern" onClick={startEditDomain} style={{ marginLeft: 'auto' }}>
                    <Pencil size={14} />
                  </button>
                </div>
              )}
            </div>

            <div className="info-full">
              <h3>Details</h3>
              {(() => {
                try {
                  const gc = server.game_config ? JSON.parse(server.game_config) : null;
                  const gameName = gc?.SERVER_NAME;
                  return gameName ? <div className="detail-row"><span>Servername (In-Game)</span><span>{gameName}</span></div> : null;
                } catch { return null; }
              })()}
              <div className="detail-row"><span>Template</span><span>{server.template_name}</span></div>
              <div className="detail-row"><span>Container-ID</span><code>{server.container_id || '—'}</code></div>
              <div className="detail-row"><span>Verbindungsadresse</span><code>{buildConnectionAddress(server, template, location?.connect_host || window.location.hostname)}</code></div>
              {location && (
                <div className="detail-row"><span>Region</span><span>{location.region_name}</span></div>
              )}
              <div className="detail-row"><span>Organisations-ID</span><span>{server.org_id}</span></div>
            </div>
          </div>
        )}
        {tab !== 'overview' && (() => {
          const active = tabs.find((t) => t.key === tab);
          return active ? renderTab(active) : null;
        })()}
      </div>

      {showMigrateModal && (
        <MigrateServerModal
          server={server}
          currentRegionId={location?.region_id ?? null}
          onClose={() => setShowMigrateModal(false)}
          onStarted={(srv) => { setServer(srv); setMigration({ step: 'stopping', percent: 2 }); setShowMigrateModal(false); }}
        />
      )}
      {showTransferModal && (
        <TransferServerModal
          server={server}
          onClose={() => setShowTransferModal(false)}
          onDone={() => { setShowTransferModal(false); navigate('/servers'); }}
        />
      )}
    </div>
  );
}
