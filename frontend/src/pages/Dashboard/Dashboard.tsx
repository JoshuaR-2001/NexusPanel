import { Link } from 'react-router-dom';
import { Server, Cpu, MemoryStick, Container, Plus, Play, Square, RotateCw, Building2 } from 'lucide-react';
import { useOrg } from '../../context/OrgContext';
import { useServerList } from '../../hooks/useServerList';
import { serverActions, statusInfo } from '../../utils/serverStatus';
import './Dashboard.css';

export default function Dashboard() {
  const { currentOrg } = useOrg();
  const { servers, loading, error, serverAction, busy, refresh, stats: { runningCount: running, totalCpu, totalRam } } =
    useServerList(currentOrg?.id ?? 0);

  const stats = [
    { icon: Server, label: 'Server', value: `${running} / ${servers.length}`, sub: 'aktiv' },
    { icon: Cpu, label: 'CPU', value: `${totalCpu} / ${currentOrg?.max_cpu_cores ?? 0}`, sub: 'Kerne' },
    { icon: MemoryStick, label: 'RAM', value: `${(totalRam / 1024).toFixed(1)} / ${((currentOrg?.max_ram_mb ?? 0) / 1024).toFixed(1)} GB`, sub: 'belegt' },
    { icon: Container, label: 'Container', value: `${servers.length} / ${currentOrg?.max_containers ?? 0}`, sub: 'Limit' },
  ];

  return (
    <div className="dashboard">
      <div className="page-header">
        <div>
          <h1>Dashboard</h1>
          <p>Übersicht deiner Game-Server{currentOrg ? ` — ${currentOrg.name}` : ''}</p>
        </div>
        <Link to="/templates" className="btn btn-primary">
          <Plus size={16} /> Neuer Server
        </Link>
      </div>

      {!loading && !currentOrg && (
        <div className="section" style={{ marginBottom: 24 }}>
          <div className="empty-state">
            <Building2 size={40} strokeWidth={1.2} />
            <h3>Keine Organisation vorhanden</h3>
            <p>Erstelle zuerst eine Organisation im Super Admin Bereich.</p>
            <Link to="/admin" className="btn btn-primary">Organisation erstellen</Link>
          </div>
        </div>
      )}

      <div className="stats-grid">
        {stats.map((stat) => (
          <div key={stat.label} className="stat-card">
            <div className="stat-icon">
              <stat.icon size={20} />
            </div>
            <div className="stat-info">
              <span className="stat-value">{stat.value}</span>
              <span className="stat-label">{stat.label} — {stat.sub}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="section">
        <div className="section-header">
          <h2>Server</h2>
        </div>
        {!loading && error && (
          <div className="empty-state" role="alert">
            <h3>Server konnten nicht geladen werden</h3>
            <p>{servers.length ? 'Angezeigt wird der zuletzt geladene Stand.' : 'Bitte gleich noch einmal versuchen.'}</p>
            <button type="button" className="btn btn-secondary" onClick={refresh}>Erneut laden</button>
          </div>
        )}
        {loading ? (
          <div className="empty-state"><p>Laden...</p></div>
        ) : servers.length === 0 ? (error ? null : (
          <div className="empty-state">
            <Server size={40} strokeWidth={1.2} />
            <h3>Keine Server vorhanden</h3>
            <p>Erstelle deinen ersten Game-Server über das Template-System.</p>
            <Link to="/templates" className="btn btn-primary">Server erstellen</Link>
          </div>
        )) : (
          <div className="server-list">
            {servers.map((server) => (
              <Link to={`/servers/${server.org_id}/${server.id}`} key={server.id} className="server-card">
                <div className="server-status" style={{ background: statusInfo(server.status).color }} />
                <div className="server-info">
                  <span className="server-name">{server.name}</span>
                  <span className="server-meta">{server.template_name} · {server.cpu_limit} CPU · {server.ram_limit_mb} MB RAM</span>
                </div>
                <div className="server-badge">{statusInfo(server.status).label}</div>
                <div className="server-actions" onClick={(e) => e.preventDefault()}>
                  {serverActions(server.status).start && (
                    <button className="icon-btn" title="Starten" disabled={busy.has(server.id)} onClick={() => serverAction(server.id, 'start')}><Play size={14} /></button>
                  )}
                  {serverActions(server.status).restart && (
                    <button className="icon-btn" title="Neustarten" disabled={busy.has(server.id)} onClick={() => serverAction(server.id, 'restart')}><RotateCw size={14} /></button>
                  )}
                  {serverActions(server.status).stop && (
                    <button className="icon-btn" title="Stoppen" disabled={busy.has(server.id)} onClick={() => serverAction(server.id, 'stop')}><Square size={14} /></button>
                  )}
                </div>
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
