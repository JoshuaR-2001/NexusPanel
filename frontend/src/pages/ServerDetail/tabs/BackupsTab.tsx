import { useEffect, useState } from 'react';
import { RotateCw, Trash2, Database, RefreshCw } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import { useLiveConnection, useLiveTopic } from '../../../context/EventsContext';

type Backup = {
  id: number;
  server_id: number;
  server_name: string | null;
  filename: string;
  size_bytes: number;
  status: 'running' | 'completed' | 'failed' | 'pending';
  error_message: string | null;
  created_at: string | null;
  completed_at: string | null;
};

type Props = {
  orgId: string;
  serverId: string;
};

interface BackupQuota {
  used_bytes: number;
  limit_gb: number;
  limit_bytes: number;
  unlimited: boolean;
}

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = bytes;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

function formatDate(iso: string | null): string {
  if (!iso) return '–';
  return new Date(iso).toLocaleString('de-DE');
}

export default function BackupsTab({ orgId, serverId }: Props) {
  const [backups, setBackups] = useState<Backup[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [quota, setQuota] = useState<BackupQuota | null>(null);
  const { connected } = useLiveConnection();

  // Mindestdauer nur beim Klick auf „Aktualisieren“, damit der Dreh sichtbar
  // ist — Nachladen per Ereignis soll nicht künstlich warten.
  async function load(manuell = false) {
    setLoading(true);
    const minDelay = manuell ? new Promise((r) => setTimeout(r, 400)) : null;
    try {
      const [res, q] = await Promise.all([
        api.get<Backup[]>(`/api/orgs/${orgId}/servers/${serverId}/backups`),
        api
          .get<BackupQuota>(`/api/orgs/${orgId}/servers/${serverId}/backups/quota`)
          .catch(() => null),
        minDelay,
      ]);
      setBackups(res);
      setQuota(q);
    } catch {
      // Toast vom API-Client
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId, serverId]);

  // Angelegt, fertig, rotiert, gelöscht — auch geplante Backups und aus
  // anderen Tabs. Nach einem Reconnect einmal nachladen.
  useLiveTopic(`server:${serverId}`, (event) => {
    if (event.type === 'backup.updated' || event.type === 'resync') void load();
  });

  async function createBackup() {
    setCreating(true);
    try {
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/backups`);
      showToast('Backup gestartet', 'success');
      // Verbunden: `backup.updated` lädt ohnehin nach, sonst selbst.
      if (!connected) await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setCreating(false);
    }
  }

  async function restoreBackup(id: number) {
    if (
      !confirm(
        'Backup wirklich wiederherstellen? Der Server wird dabei gestoppt und überschrieben.',
      )
    )
      return;
    setBusyId(id);
    try {
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/backups/${id}/restore`);
      showToast('Backup wiederhergestellt', 'success');
      await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setBusyId(null);
    }
  }

  async function deleteBackup(id: number) {
    if (!confirm('Backup wirklich löschen?')) return;
    setBusyId(id);
    try {
      await api.delete(`/api/orgs/${orgId}/servers/${serverId}/backups/${id}`);
      showToast('Backup gelöscht', 'success');
      if (!connected) await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setBusyId(null);
    }
  }

  const statusBadge = (status: Backup['status']) => {
    const colors: Record<string, string> = {
      running: 'var(--acc)',
      pending: 'var(--acc)',
      completed: 'var(--ok)',
      failed: 'var(--err)',
    };
    const labels: Record<string, string> = {
      running: 'Läuft',
      pending: 'Wartet',
      completed: 'Fertig',
      failed: 'Fehler',
    };
    return (
      <span
        style={{
          padding: '2px 8px',
          borderRadius: 4,
          background: colors[status] ?? 'var(--txt-mut)',
          color: '#fff',
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        {labels[status] ?? status}
      </span>
    );
  };

  const quotaExceeded =
    !!quota && !quota.unlimited && quota.used_bytes > quota.limit_bytes;

  return (
    <div className="section">
      <div className="section-header">
        <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Database size={20} /> Backups
          {quota && (
            <span
              style={{
                fontSize: 13,
                fontWeight: 400,
                color: quotaExceeded ? 'var(--err, #e5484d)' : 'var(--txt-mut)',
              }}
              title={
                quota.unlimited
                  ? 'Kein Backup-Kontingent gesetzt'
                  : 'Belegt / Kontingent pro Container. Bei Überschreitung werden die ältesten Backups automatisch entfernt.'
              }
            >
              {quota.unlimited
                ? `${formatBytes(quota.used_bytes)} / unbegrenzt`
                : `${formatBytes(quota.used_bytes)} / ${quota.limit_gb} GB`}
            </span>
          )}
        </h2>
        <div style={{ display: 'flex', gap: 8 }}>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => void load(true)}
            disabled={loading}
            title="Liste neu laden"
          >
            <RefreshCw
              size={14}
              style={{
                animation: loading ? 'spin 0.7s linear infinite' : undefined,
              }}
            />
            {loading ? 'Lädt…' : 'Aktualisieren'}
          </button>
          <button
            className="btn btn-primary btn-sm"
            onClick={createBackup}
            disabled={creating}
          >
            {creating ? 'Wird erstellt…' : 'Neues Backup'}
          </button>
        </div>
      </div>

      {loading && backups.length === 0 ? (
        <div className="empty-state">
          <p>Lade Backups…</p>
        </div>
      ) : backups.length === 0 ? (
        <div className="empty-state">
          <Database size={32} style={{ opacity: 0.4, marginBottom: 8 }} />
          <p>Noch keine Backups vorhanden.</p>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Klicke auf „Neues Backup", um den aktuellen Server-Stand zu sichern.
          </p>
        </div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Dateiname</th>
              <th>Status</th>
              <th>Größe</th>
              <th>Erstellt</th>
              <th>Abgeschlossen</th>
              <th style={{ width: 200 }}>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {backups.map((b) => (
              <tr key={b.id}>
                <td style={{ fontFamily: 'var(--mono)', fontSize: 13 }}>{b.filename}</td>
                <td>
                  {statusBadge(b.status)}
                  {b.status === 'failed' && b.error_message && (
                    <div style={{ fontSize: 11, color: 'var(--err)', marginTop: 4 }}>
                      {b.error_message}
                    </div>
                  )}
                </td>
                <td>{formatBytes(b.size_bytes)}</td>
                <td>{formatDate(b.created_at)}</td>
                <td>{formatDate(b.completed_at)}</td>
                <td>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => restoreBackup(b.id)}
                      disabled={b.status !== 'completed' || busyId === b.id}
                      title="Wiederherstellen"
                    >
                      <RotateCw size={14} /> Restore
                    </button>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => deleteBackup(b.id)}
                      disabled={busyId === b.id}
                      title="Löschen"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
