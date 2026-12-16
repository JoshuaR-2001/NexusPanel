import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Server, Play, Square, RotateCw, Plus, Upload } from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import { useServerList } from '../../hooks/useServerList';
import { serverActions, statusInfo } from '../../utils/serverStatus';
import { TransferServerModal } from '../../components/ServerMove/ServerMoveModals';
import '../Dashboard/Dashboard.css';

export default function ServerList() {
  const { currentOrg } = useOrg();
  const navigate = useNavigate();
  const { servers, loading, error, serverAction, busy, refresh } = useServerList(currentOrg?.id ?? 0);
  const [showTransferModal, setShowTransferModal] = useState(false);
  const [selectedServer, setSelectedServer] = useState<{id: number, org_id: number, name: string} | null>(null);
  // Region je Server (nur angezeigt, wenn die Server nicht alle in derselben liegen
  // oder die Org mehrere Regionen nutzen darf).
  const [regionOf, setRegionOf] = useState<Record<number, string>>({});
  const [regionCount, setRegionCount] = useState(0);

  // Regionen der Org: nur je Org. Zuordnung Server → Region: erst wenn die Liste geladen ist und
  // wieder, wenn Server dazukommen oder wegfallen (nicht bei jedem Status- oder Längenzwischenstand).
  const orgId = currentOrg?.id;
  const serverIds = servers.map((s) => s.id).join(',');
  useEffect(() => {
    if (!orgId || loading) return;
    api.get<Record<string, { region_name: string }>>(`/api/orgs/${orgId}/regions/servers`, { silent: true })
      .then((map) => setRegionOf(Object.fromEntries(Object.entries(map).map(([id, v]) => [Number(id), v.region_name]))))
      .catch(() => setRegionOf({}));
  }, [orgId, loading, serverIds]);
  useEffect(() => {
    if (!orgId) return;
    api.get<unknown[]>(`/api/orgs/${orgId}/regions`, { silent: true })
      .then((list) => setRegionCount(Array.isArray(list) ? list.length : 0))
      .catch(() => setRegionCount(0));
  }, [orgId]);
  const showRegions = regionCount > 1 || new Set(Object.values(regionOf)).size > 1;

  const handleServerClick = (orgId: number, serverId: number) => {
    navigate(`/servers/${orgId}/${serverId}`);
  };

  const handleTransferClick = (e: React.MouseEvent, orgId: number, serverId: number, name: string) => {
    e.stopPropagation();
    setSelectedServer({ id: serverId, org_id: orgId, name });
    setShowTransferModal(true);
  };

  return (
    <div className="dashboard">
      <div className="page-header">
        <div>
          <h1>Server</h1>
          <p>Verwalte deine Game-Server{currentOrg ? ` — ${currentOrg.name}` : ''}</p>
        </div>
        <Link to="/templates" className="btn btn-primary">
          <Plus size={16} /> Neuer Server
        </Link>
      </div>

      <div className="section">
        <div className="section-header">
          <h2>Alle Server</h2>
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
              <div key={server.id} className="server-card" onClick={() => handleServerClick(server.org_id, server.id)}>
                <div className="server-status" style={{ background: statusInfo(server.status).color }} />
                <div className="server-info">
                  <span className="server-name">{server.name}</span>
                  <span className="server-meta">{server.template_name} · {server.cpu_limit} CPU · {server.ram_limit_mb} MB RAM{showRegions && regionOf[server.id] ? ` · ${regionOf[server.id]}` : ''}</span>
                </div>
                <div className="server-badge">{statusInfo(server.status).label}</div>
                {/* stopPropagation: ein Klick auf einen gesperrten Knopf soll nicht die Karte öffnen. */}
                <div className="server-actions" onClick={(e) => { e.preventDefault(); e.stopPropagation(); }}>
                  {serverActions(server.status).start && (
                    <button className="icon-btn" title="Starten" disabled={busy.has(server.id)} onClick={(e) => { e.stopPropagation(); serverAction(server.id, 'start'); }}><Play size={14} /></button>
                  )}
                  {serverActions(server.status).restart && (
                    <button className="icon-btn" title="Neustarten" disabled={busy.has(server.id)} onClick={(e) => { e.stopPropagation(); serverAction(server.id, 'restart'); }}><RotateCw size={14} /></button>
                  )}
                  {serverActions(server.status).stop && (
                    <button className="icon-btn" title="Stoppen" disabled={busy.has(server.id)} onClick={(e) => { e.stopPropagation(); serverAction(server.id, 'stop'); }}><Square size={14} /></button>
                  )}
                  <button className="icon-btn" title="Übertragen" onClick={(e) => handleTransferClick(e, server.org_id, server.id, server.name)}><Upload size={14} /></button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {showTransferModal && selectedServer && (
        <TransferServerModal
          server={selectedServer}
          onClose={() => { setShowTransferModal(false); setSelectedServer(null); }}
          onDone={() => {
            refresh();
            setShowTransferModal(false);
            setSelectedServer(null);
          }}
        />
      )}
    </div>
  );
}
