import { useEffect, useState } from 'react';
import { Users, Building2, Server, Cpu, MemoryStick, TrendingUp } from 'lucide-react';
import { api } from '../../api/client';

interface DashboardData {
  total_users: number;
  total_orgs: number;
  total_servers: number;
  server_by_status: Record<string, number>;
  total_cpu_allocated: number;
  total_ram_allocated_mb: number;
  user_growth: { date: string; count: number }[];
  server_growth: { date: string; count: number }[];
  top_orgs: { name: string; server_count: number }[];
}

export default function AdminDashboard() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api.get<DashboardData>('/api/admin/dashboard')
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="empty-state"><p>Laden...</p></div>;
  if (!data) return <div className="empty-state"><p>Fehler beim Laden</p></div>;

  const stats = [
    { icon: Users, label: 'Benutzer', value: data.total_users, color: '#6366f1' },
    { icon: Building2, label: 'Organisationen', value: data.total_orgs, color: '#8b5cf6' },
    { icon: Server, label: 'Server', value: data.total_servers, color: '#c084fc' },
    { icon: Cpu, label: 'CPU zugewiesen', value: `${data.total_cpu_allocated} Kerne`, color: '#22c55e' },
    { icon: MemoryStick, label: 'RAM zugewiesen', value: `${(data.total_ram_allocated_mb / 1024).toFixed(1)} GB`, color: '#3b82f6' },
  ];

  const maxGrowth = Math.max(...data.user_growth.map(g => g.count), 1);
  const maxSrvGrowth = Math.max(...data.server_growth.map(g => g.count), 1);

  return (
    <div>
      {/* Stat Cards */}
      <div className="stats-grid" style={{ marginBottom: 24 }}>
        {stats.map((s) => (
          <div key={s.label} className="stat-card">
            <div className="stat-icon" style={{ background: s.color, color: '#fff' }}>
              <s.icon size={20} />
            </div>
            <div className="stat-info">
              <span className="stat-value">{s.value}</span>
              <span className="stat-label">{s.label}</span>
            </div>
          </div>
        ))}
      </div>

      {/* Server Status */}
      <div className="section" style={{ marginBottom: 24 }}>
        <div className="section-header"><h2>Server-Status</h2></div>
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
          {Object.entries(data.server_by_status).map(([status, count]) => {
            const colors: Record<string, string> = {
              running: 'var(--ok)',
              stopped: 'var(--off)',
              error: 'var(--err)',
              creating: 'var(--acc)',
            };
            return (
              <div key={status} style={{
                display: 'flex', alignItems: 'center', gap: 8,
                background: 'var(--surface)', padding: '10px 16px', borderRadius: 8,
                border: '1px solid var(--line)',
              }}>
                <div style={{
                  width: 10, height: 10, borderRadius: '50%',
                  background: colors[status] ?? 'var(--txt)',
                }} />
                <span style={{ color: 'var(--txt)', fontWeight: 500 }}>{count}</span>
                <span style={{ color: 'var(--txt)', fontSize: 13 }}>{status}</span>
              </div>
            );
          })}
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 20 }}>
        {/* User-Wachstum */}
        <div className="section">
          <div className="section-header">
            <h2><TrendingUp size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Benutzer-Wachstum (30 Tage)</h2>
          </div>
          {data.user_growth.length === 0 ? (
            <p style={{ color: 'var(--txt)', padding: 16 }}>Keine neuen Benutzer</p>
          ) : (
            <div style={{ padding: '12px 16px' }}>
              {data.user_growth.map((g) => (
                <div key={g.date} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                  <span style={{ fontSize: 12, color: 'var(--txt)', minWidth: 80 }}>{g.date}</span>
                  <div style={{
                    height: 18, borderRadius: 4,
                    background: 'linear-gradient(90deg, #6366f1, #8b5cf6)',
                    width: `${(g.count / maxGrowth) * 100}%`, minWidth: 20,
                    display: 'flex', alignItems: 'center', justifyContent: 'flex-end',
                    paddingRight: 6, fontSize: 11, color: '#fff', fontWeight: 600,
                  }}>
                    {g.count}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Server-Wachstum */}
        <div className="section">
          <div className="section-header">
            <h2><TrendingUp size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />Server-Wachstum (30 Tage)</h2>
          </div>
          {data.server_growth.length === 0 ? (
            <p style={{ color: 'var(--txt)', padding: 16 }}>Keine neuen Server</p>
          ) : (
            <div style={{ padding: '12px 16px' }}>
              {data.server_growth.map((g) => (
                <div key={g.date} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                  <span style={{ fontSize: 12, color: 'var(--txt)', minWidth: 80 }}>{g.date}</span>
                  <div style={{
                    height: 18, borderRadius: 4,
                    background: 'linear-gradient(90deg, #c084fc, #a855f7)',
                    width: `${(g.count / maxSrvGrowth) * 100}%`, minWidth: 20,
                    display: 'flex', alignItems: 'center', justifyContent: 'flex-end',
                    paddingRight: 6, fontSize: 11, color: '#fff', fontWeight: 600,
                  }}>
                    {g.count}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Top Orgs */}
      <div className="section" style={{ marginTop: 20 }}>
        <div className="section-header"><h2>Top Organisationen</h2></div>
        <table className="data-table">
          <thead>
            <tr><th>Organisation</th><th>Server</th></tr>
          </thead>
          <tbody>
            {data.top_orgs.map((org) => (
              <tr key={org.name}>
                <td>{org.name}</td>
                <td>{org.server_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
