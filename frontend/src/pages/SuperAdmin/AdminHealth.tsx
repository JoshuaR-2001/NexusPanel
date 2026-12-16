import { useEffect, useState } from 'react';
import { Activity, Database, Container, HardDrive, RefreshCw } from 'lucide-react';
import { useVisibleInterval } from '../../hooks/useVisibleInterval';
import { api } from '../../api/client';

interface DiskInfo {
  path: string;
  total_gb: number;
  used_gb: number;
  free_gb: number;
  percent: number;
}

interface ContainerInfo {
  id: string;
  name: string;
  image: string;
  status: string;
  state: string;
}

interface HealthData {
  status: string;
  database: {
    status: string;
    version?: string;
    tables?: { name: string; rows: number; size_mb: number }[];
    total_size_mb?: number;
    error?: string;
  };
  docker: {
    status: string;
    version?: string;
    containers_running?: number;
    containers_stopped?: number;
    containers_total?: number;
    images?: number;
    memory_total_gb?: number;
    cpus?: number;
    containers?: ContainerInfo[];
    error?: string;
  };
  disk: DiskInfo[];
}

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    ok: 'var(--ok)',
    warning: '#f59e0b',
    degraded: 'var(--err)',
    error: 'var(--err)',
  };
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 6,
      padding: '3px 10px', borderRadius: 12, fontSize: 12, fontWeight: 600,
      background: `${colors[status] ?? 'var(--txt)'}22`,
      color: colors[status] ?? 'var(--txt)',
    }}>
      <span style={{ width: 7, height: 7, borderRadius: '50%', background: colors[status] ?? 'var(--txt)' }} />
      {status.toUpperCase()}
    </span>
  );
}

function DiskBar({ disk }: { disk: DiskInfo }) {
  const color = disk.percent > 90 ? 'var(--err)' : disk.percent > 70 ? '#f59e0b' : 'var(--ok)';
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ fontWeight: 500, color: 'var(--txt)', fontSize: 13 }}>{disk.path}</span>
        <span style={{ fontSize: 12, color: 'var(--txt)' }}>{disk.used_gb} / {disk.total_gb} GB ({disk.percent}%)</span>
      </div>
      <div style={{ height: 8, borderRadius: 4, background: 'var(--line)' }}>
        <div style={{ height: '100%', borderRadius: 4, background: color, width: `${disk.percent}%`, transition: 'width 0.3s' }} />
      </div>
    </div>
  );
}

export default function AdminHealth() {
  const [data, setData] = useState<HealthData | null>(null);
  const [loading, setLoading] = useState(true);

  function load() {
    setLoading(true);
    api.get<HealthData>('/api/admin/health')
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }

  useEffect(() => { load(); }, []);

  // Auto-Refresh alle 30 Sekunden, nur im sichtbaren Tab
  useVisibleInterval(load, 30000);

  if (loading && !data) return <div className="empty-state"><p>Laden...</p></div>;
  if (!data) return <div className="empty-state"><p>Fehler beim Laden</p></div>;

  return (
    <div>
      {/* Gesamtstatus */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 20 }}>
        <Activity size={20} />
        <span style={{ fontWeight: 600, color: 'var(--txt)' }}>System-Status:</span>
        <StatusBadge status={data.status} />
        <button className="btn btn-secondary" onClick={load} style={{ marginLeft: 'auto', padding: '6px 12px', fontSize: 12 }}>
          <RefreshCw size={13} style={{ marginRight: 4 }} /> Aktualisieren
        </button>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 20 }}>
        {/* Datenbank */}
        <div className="section">
          <div className="section-header">
            <h2><Database size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Datenbank</h2>
            <StatusBadge status={data.database.status} />
          </div>
          <div style={{ padding: '12px 16px' }}>
            {data.database.version && <p style={{ fontSize: 13, marginBottom: 8 }}>Version: <strong>{data.database.version}</strong></p>}
            {data.database.total_size_mb !== undefined && <p style={{ fontSize: 13, marginBottom: 12 }}>Gesamtgroesse: <strong>{data.database.total_size_mb} MB</strong></p>}
            {data.database.error && <p style={{ color: 'var(--err)', fontSize: 13 }}>{data.database.error}</p>}
            {data.database.tables && (
              <table className="data-table" style={{ fontSize: 12 }}>
                <thead><tr><th>Tabelle</th><th>Zeilen</th><th>MB</th></tr></thead>
                <tbody>
                  {data.database.tables.map((t) => (
                    <tr key={t.name}><td>{t.name}</td><td>{t.rows}</td><td>{t.size_mb}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        {/* Docker */}
        <div className="section">
          <div className="section-header">
            <h2><Container size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Docker</h2>
            <StatusBadge status={data.docker.status} />
          </div>
          <div style={{ padding: '12px 16px' }}>
            {data.docker.version && <p style={{ fontSize: 13, marginBottom: 4 }}>Version: <strong>{data.docker.version}</strong></p>}
            {data.docker.cpus !== undefined && <p style={{ fontSize: 13, marginBottom: 4 }}>CPUs: <strong>{data.docker.cpus}</strong></p>}
            {data.docker.memory_total_gb !== undefined && <p style={{ fontSize: 13, marginBottom: 4 }}>RAM: <strong>{data.docker.memory_total_gb} GB</strong></p>}
            {data.docker.images !== undefined && <p style={{ fontSize: 13, marginBottom: 12 }}>Images: <strong>{data.docker.images}</strong></p>}
            {data.docker.error && <p style={{ color: 'var(--err)', fontSize: 13 }}>{data.docker.error}</p>}
            {data.docker.containers && data.docker.containers.length > 0 && (
              <table className="data-table" style={{ fontSize: 12 }}>
                <thead><tr><th>Name</th><th>Image</th><th>Status</th></tr></thead>
                <tbody>
                  {data.docker.containers.map((c) => (
                    <tr key={c.id}>
                      <td style={{ fontWeight: 500 }}>{c.name}</td>
                      <td style={{ maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis' }}>{c.image}</td>
                      <td>
                        <span style={{
                          color: c.status === 'running' ? 'var(--ok)' : 'var(--off)',
                          fontWeight: 500,
                        }}>{c.status}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>

      {/* Disk */}
      <div className="section" style={{ marginTop: 20 }}>
        <div className="section-header">
          <h2><HardDrive size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Festplatten</h2>
        </div>
        <div style={{ padding: '12px 16px' }}>
          {data.disk.map((d) => <DiskBar key={d.path} disk={d} />)}
        </div>
      </div>
    </div>
  );
}
