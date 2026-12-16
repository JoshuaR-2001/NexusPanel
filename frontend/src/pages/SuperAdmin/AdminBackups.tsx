import { useEffect, useState } from 'react';
import { Archive, Download, RotateCw, Trash2, Plus, FolderOpen } from 'lucide-react';
import { useVisibleInterval } from '../../hooks/useVisibleInterval';
import { api, showToast } from '../../api/client';
import Modal from '../../components/Modal/Modal';

interface BackupItem {
  id: number;
  server_id: number;
  server_name: string | null;
  org_id: number;
  filename: string;
  size_bytes: number;
  status: string;
  error_message: string | null;
  created_at: string | null;
  completed_at: string | null;
}

interface BackupSettings {
  backup_path: string;
  path_exists: boolean;
}

interface ServerOption {
  id: number;
  name: string;
  org_id: number;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function formatDate(iso: string | null): string {
  if (!iso) return '-';
  return new Date(iso).toLocaleString('de-DE');
}

export default function AdminBackups() {
  const [backups, setBackups] = useState<BackupItem[]>([]);
  const [settings, setSettings] = useState<BackupSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [servers, setServers] = useState<ServerOption[]>([]);
  const [selectedServer, setSelectedServer] = useState<number>(0);
  const [creating, setCreating] = useState(false);

  function load() {
    setLoading(true);
    Promise.all([
      api.get<BackupItem[]>('/api/admin/backups'),
      api.get<BackupSettings>('/api/admin/backups/settings'),
    ])
      .then(([b, s]) => { setBackups(Array.isArray(b) ? b : []); setSettings(s); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }

  useEffect(() => { load(); }, []);

  // Auto-Refresh fuer laufende Backups: nur die Liste (Einstellungen ändern sich hier nicht von selbst),
  // nur im sichtbaren Tab.
  const running = backups.some(b => b.status === 'running' || b.status === 'pending');
  useVisibleInterval(() => {
    api.get<BackupItem[]>('/api/admin/backups')
      .then((b) => setBackups(Array.isArray(b) ? b : []))
      .catch(() => {});
  }, running ? 5000 : null);

  function openCreate() {
    api.get<ServerOption[]>('/api/admin/servers')
      .then((all) => {
        setServers(Array.isArray(all) ? all : []);
        if (all.length > 0) setSelectedServer(all[0].id);
      })
      .catch(() => setServers([]));
    setShowCreate(true);
  }

  async function createBackup() {
    if (!selectedServer) return;
    setCreating(true);
    try {
      await api.post('/api/admin/backups', { server_id: selectedServer });
      showToast('Backup gestartet', 'success');
      setShowCreate(false);
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    } finally {
      setCreating(false);
    }
  }

  async function restoreBackup(id: number) {
    if (!confirm('Backup wirklich wiederherstellen? Der Server wird dabei neugestartet.')) return;
    try {
      await api.post(`/api/admin/backups/${id}/restore`);
      showToast('Backup wiederhergestellt', 'success');
    } catch {
      // Fehler wird vom API-Client angezeigt
    }
  }

  async function deleteBackup(id: number) {
    if (!confirm('Backup unwiderruflich loeschen?')) return;
    try {
      await api.delete(`/api/admin/backups/${id}`);
      showToast('Backup geloescht', 'success');
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    }
  }

  if (loading) return <div className="empty-state"><p>Laden...</p></div>;

  const statusColors: Record<string, string> = {
    completed: 'var(--ok)',
    running: '#f59e0b',
    pending: 'var(--txt)',
    failed: 'var(--err)',
  };

  return (
    <div>
      {/* Einstellungen */}
      {settings && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 10, marginBottom: 20,
          padding: '10px 16px', background: 'var(--surface)', borderRadius: 8,
          border: '1px solid var(--line)', fontSize: 13,
        }}>
          <FolderOpen size={16} />
          <span>Backup-Pfad: <strong>{settings.backup_path}</strong></span>
          {!settings.path_exists && (
            <span style={{ color: 'var(--err)', marginLeft: 8 }}>
              (Verzeichnis existiert nicht — wird automatisch erstellt)
            </span>
          )}
        </div>
      )}

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h2 style={{ margin: 0, fontSize: 16 }}>Backups ({backups.length})</h2>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={load} style={{ padding: '6px 12px', fontSize: 12 }}>
            <RotateCw size={13} /> Aktualisieren
          </button>
          <button className="btn btn-primary" onClick={openCreate} style={{ padding: '6px 12px', fontSize: 12 }}>
            <Plus size={13} /> Neues Backup
          </button>
        </div>
      </div>

      {backups.length === 0 ? (
        <div className="empty-state">
          <Archive size={40} strokeWidth={1.2} />
          <h3>Keine Backups vorhanden</h3>
          <p>Erstelle dein erstes Server-Backup.</p>
        </div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Server</th>
              <th>Dateiname</th>
              <th>Groesse</th>
              <th>Status</th>
              <th>Erstellt</th>
              <th>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {backups.map((b) => (
              <tr key={b.id}>
                <td style={{ fontWeight: 500 }}>{b.server_name ?? `#${b.server_id}`}</td>
                <td style={{ fontSize: 12, fontFamily: 'var(--mono)' }}>{b.filename}</td>
                <td>{formatSize(b.size_bytes)}</td>
                <td>
                  <span style={{ color: statusColors[b.status] ?? 'var(--txt)', fontWeight: 500, fontSize: 13 }}>
                    {b.status}
                  </span>
                  {b.error_message && (
                    <span style={{ display: 'block', fontSize: 11, color: 'var(--err)' }}>
                      {b.error_message}
                    </span>
                  )}
                </td>
                <td style={{ fontSize: 12 }}>{formatDate(b.created_at)}</td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    {b.status === 'completed' && (
                      <button className="icon-btn" title="Wiederherstellen" onClick={() => restoreBackup(b.id)}>
                        <Download size={14} />
                      </button>
                    )}
                    <button className="icon-btn" title="Loeschen" onClick={() => deleteBackup(b.id)}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {/* Erstellen-Modal */}
      <Modal title="Neues Backup erstellen" open={showCreate} onClose={() => setShowCreate(false)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <label className="form-label">
            Server
            <select
              className="form-input"
              value={selectedServer}
              onChange={(e) => setSelectedServer(Number(e.target.value))}
            >
              {servers.length === 0 && <option value={0}>Keine Server verfuegbar</option>}
              {servers.map((s) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </label>
          <p style={{ fontSize: 12, color: 'var(--txt)' }}>
            Das gesamte Container-Filesystem wird gesichert nach: <strong>{settings?.backup_path ?? '/home/backups'}</strong>
          </p>
          <button
            className="btn btn-primary"
            onClick={createBackup}
            disabled={creating || !selectedServer}
          >
            {creating ? 'Wird erstellt...' : 'Backup starten'}
          </button>
        </div>
      </Modal>
    </div>
  );
}
