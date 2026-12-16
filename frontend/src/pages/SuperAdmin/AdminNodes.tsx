import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Plus, RefreshCw, Download, KeyRound, Trash2, Power, Pencil, Building2, BookOpen } from 'lucide-react';
import { useVisibleInterval } from '../../hooks/useVisibleInterval';
import { api, showToast } from '../../api/client';
import AdminPage from '../../components/AdminLayout/AdminPage';
import Modal from '../../components/Modal/Modal';

export interface AdminNode {
  id: number;
  name: string;
  region_id: number;
  is_local: boolean;
  status: 'pending' | 'online' | 'offline' | 'disabled';
  wg_ip: string | null;
  public_host: string | null;
  max_cpu_cores: number;
  max_ram_mb: number;
  used_cpu_cores: number;
  used_ram_mb: number;
  server_count: number;
  last_seen_at: string | null;
  last_handshake: number | null;
}

export interface AdminRegion {
  id: number;
  slug: string;
  name: string;
  description: string | null;
  enabled: boolean;
  is_default: boolean;
  org_count: number;
  org_ids: number[];
  nodes: AdminNode[];
}

interface RegionsResponse {
  regions: AdminRegion[];
  wireguard: { configured: boolean; endpoint: string | null; subnet: string };
}

interface NodeConfig {
  filename: string;
  config: string;
}

const STATUS: Record<AdminNode['status'], { label: string; color: string }> = {
  online: { label: 'Online', color: 'var(--ok)' },
  offline: { label: 'Nicht erreichbar', color: 'var(--err)' },
  pending: { label: 'Wartet auf Verbindung', color: '#f59e0b' },
  disabled: { label: 'Deaktiviert', color: 'var(--txt-mut)' },
};

const inputStyle = { background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' };

function StatusBadge({ status }: { status: AdminNode['status'] }) {
  const s = STATUS[status] ?? STATUS.offline;
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600, color: s.color }}>
      <span style={{ width: 7, height: 7, borderRadius: '50%', background: s.color }} />
      {s.label}
    </span>
  );
}

/** „4 / 16 Kerne“ bzw. „4 Kerne (kein Limit)“. */
function usage(used: number, max: number, unit: string) {
  return max > 0 ? `${used} / ${max} ${unit}` : `${used} ${unit} (kein Limit)`;
}

function gb(mb: number) {
  return Math.round((mb / 1024) * 10) / 10;
}

/** Konfiguration als Datei speichern — sie wird nur dieses eine Mal ausgeliefert. */
function downloadConfig(conf: NodeConfig) {
  const blob = new Blob([conf.config], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = conf.filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export default function AdminNodes() {
  const [data, setData] = useState<RegionsResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const [regionModal, setRegionModal] = useState<{ editing: AdminRegion | null } | null>(null);
  const [regionSlug, setRegionSlug] = useState('');
  const [regionName, setRegionName] = useState('');
  const [regionDesc, setRegionDesc] = useState('');

  const [nodeModal, setNodeModal] = useState<{ regionId: number; editing: AdminNode | null } | null>(null);
  const [nodeName, setNodeName] = useState('');
  const [nodeCpu, setNodeCpu] = useState(0);
  const [nodeRamGb, setNodeRamGb] = useState(0);
  const [nodeHost, setNodeHost] = useState('');

  const [issued, setIssued] = useState<(NodeConfig & { nodeName: string }) | null>(null);

  // Welche Organisationen eine Region nutzen dürfen
  const [allOrgs, setAllOrgs] = useState<{ id: number; name: string }[]>([]);
  const [orgsModal, setOrgsModal] = useState<AdminRegion | null>(null);
  const [orgIds, setOrgIds] = useState<Set<number>>(new Set());

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.get<RegionsResponse>('/api/admin/regions'));
    } catch {
      /* Toast kommt aus dem API-Client */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // Status ändert sich ohne Zutun (Heartbeat alle 30 s) — leise nachladen, nur im sichtbaren Tab.
  useVisibleInterval(() => {
    api.get<RegionsResponse>('/api/admin/regions', { silent: true }).then(setData).catch(() => {});
  }, 15000);

  useEffect(() => {
    api.get<{ id: number; name: string }[]>('/api/orgs', { silent: true })
      .then((list) => setAllOrgs(Array.isArray(list) ? list : []))
      .catch(() => setAllOrgs([]));
  }, []);

  function openOrgs(region: AdminRegion) {
    setOrgIds(new Set(region.org_ids ?? []));
    setOrgsModal(region);
  }

  function toggleOrg(id: number) {
    setOrgIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function saveOrgs() {
    if (!orgsModal) return;
    try {
      await api.put(`/api/admin/regions/${orgsModal.id}/orgs`, { org_ids: [...orgIds] });
      showToast('Freigaben gespeichert', 'success');
      setOrgsModal(null);
      load();
    } catch { /* Toast */ }
  }

  function openRegion(editing: AdminRegion | null) {
    setRegionSlug(editing?.slug ?? '');
    setRegionName(editing?.name ?? '');
    setRegionDesc(editing?.description ?? '');
    setRegionModal({ editing });
  }

  async function saveRegion() {
    if (!regionModal) return;
    try {
      if (regionModal.editing) {
        await api.patch(`/api/admin/regions/${regionModal.editing.id}`, { name: regionName, description: regionDesc || null });
      } else {
        await api.post('/api/admin/regions', { slug: regionSlug, name: regionName, description: regionDesc || null });
      }
      setRegionModal(null);
      load();
    } catch { /* Toast */ }
  }

  async function toggleRegion(region: AdminRegion) {
    try {
      await api.patch(`/api/admin/regions/${region.id}`, { enabled: !region.enabled });
      load();
    } catch { /* Toast */ }
  }

  async function deleteRegion(region: AdminRegion) {
    if (!confirm(`Region „${region.name}“ löschen?`)) return;
    try {
      await api.delete(`/api/admin/regions/${region.id}`);
      load();
    } catch { /* Toast */ }
  }

  function openNode(regionId: number, editing: AdminNode | null) {
    setNodeName(editing?.name ?? '');
    setNodeCpu(editing?.max_cpu_cores ?? 0);
    setNodeRamGb(editing ? gb(editing.max_ram_mb) : 0);
    setNodeHost(editing?.public_host ?? '');
    setNodeModal({ regionId, editing });
  }

  async function saveNode() {
    if (!nodeModal) return;
    // RAM wird in GB angezeigt, aber in MB gespeichert. Nur senden, wenn das
    // Feld wirklich geändert wurde — sonst verfälschte das Runden den Wert.
    const editing = nodeModal.editing;
    const ramChanged = !editing || nodeRamGb !== gb(editing.max_ram_mb);
    const body = {
      max_cpu_cores: nodeCpu,
      ...(ramChanged ? { max_ram_mb: Math.round(nodeRamGb * 1024) } : {}),
      public_host: nodeHost || null,
    };
    try {
      if (nodeModal.editing) {
        await api.patch(`/api/admin/nodes/${nodeModal.editing.id}`, body);
      } else {
        const res = await api.post<NodeConfig & { node: AdminNode }>('/api/admin/nodes', {
          ...body,
          name: nodeName,
          region_id: nodeModal.regionId,
        });
        setIssued({ filename: res.filename, config: res.config, nodeName: res.node.name });
      }
      setNodeModal(null);
      load();
    } catch { /* Toast */ }
  }

  async function rekey(node: AdminNode) {
    if (!confirm(`Neue Konfiguration für „${node.name}“ erzeugen?\n\nDie bisherige Datei wird ungültig — der Slave verliert die Verbindung, bis die neue eingespielt ist.`)) return;
    try {
      const res = await api.post<NodeConfig>(`/api/admin/nodes/${node.id}/rekey`);
      setIssued({ ...res, nodeName: node.name });
      load();
    } catch { /* Toast */ }
  }

  async function toggleNode(node: AdminNode) {
    const disable = node.status !== 'disabled';
    if (disable && !confirm(`Node „${node.name}“ deaktivieren?\n\nDer Tunnel wird getrennt. Server dort laufen weiter, sind aber vom Panel aus nicht steuerbar.`)) return;
    try {
      await api.patch(`/api/admin/nodes/${node.id}`, { disabled: disable });
      load();
    } catch { /* Toast */ }
  }

  async function deleteNode(node: AdminNode) {
    if (!confirm(`Node „${node.name}“ endgültig entfernen?`)) return;
    try {
      await api.delete(`/api/admin/nodes/${node.id}`);
      showToast('Node entfernt', 'success');
      load();
    } catch { /* Toast */ }
  }

  const wg = data?.wireguard;

  return (
    <AdminPage
      title="Regionen & Nodes"
      subtitle="Rechner, auf denen Server laufen. Organisationen wählen beim Erstellen eine Region — welche sie nutzen dürfen, legst du hier je Region über „Organisationen“ fest."
      actions={
        <>
          <Link className="btn btn-secondary btn-sm" to="/docs/multi-node"><BookOpen size={14} /> Anleitung</Link>
          <button className="btn btn-secondary btn-sm" onClick={load} disabled={loading}><RefreshCw size={14} /> Aktualisieren</button>
          <button className="btn btn-primary btn-sm" onClick={() => openRegion(null)}><Plus size={14} /> Region</button>
        </>
      }
    >
      {wg && !wg.configured && (
        <div className="section" style={{ borderLeft: '3px solid #f59e0b' }}>
          <strong>WireGuard ist noch nicht eingerichtet.</strong>
          <p style={{ color: 'var(--txt-mut)', margin: '6px 0 0' }}>
            Um weitere Rechner anzuhängen, in der <code>.env</code> des Masters <code>WG_ENDPOINT</code> und{' '}
            <code>WG_API_SECRET</code> setzen und den Stack mit <code>--profile multinode</code> starten. Bis dahin läuft
            alles wie gewohnt auf diesem Rechner.
          </p>
        </div>
      )}

      {loading && !data && <p>Lade…</p>}

      {data?.regions.map((region) => (
        <div className="section" key={region.id}>
          <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <h2 style={{ margin: 0 }}>
                {region.name} <code style={{ fontSize: 12 }}>{region.slug}</code>
                {region.is_default && <span style={{ marginLeft: 8, fontSize: 12, color: 'var(--txt-mut)' }} title="Neue Organisationen bekommen diese Region automatisch">Standard-Region</span>}
                {!region.enabled && <span style={{ marginLeft: 8, fontSize: 12, color: 'var(--err)' }}>deaktiviert</span>}
              </h2>
              <span style={{ fontSize: 12, color: 'var(--txt-mut)' }}>
                {region.description ? `${region.description} · ` : ''}
                {(region.org_ids ?? []).length === 0
                  ? 'für keine Organisation freigegeben'
                  : `freigegeben für: ${(region.org_ids ?? []).map((id) => allOrgs.find((o) => o.id === id)?.name ?? `#${id}`).join(', ')}`}
              </span>
            </div>
            <div style={{ display: 'flex', gap: 4 }}>
              <button className="btn btn-secondary btn-sm" onClick={() => openNode(region.id, null)} disabled={!wg?.configured} title={wg?.configured ? '' : 'Erst WireGuard einrichten'}>
                <Plus size={14} /> Node
              </button>
              <button className="btn btn-secondary btn-sm" onClick={() => openOrgs(region)}>
                <Building2 size={14} /> Organisationen
              </button>
              <button className="icon-btn" title="Region bearbeiten" onClick={() => openRegion(region)}><Pencil size={14} /></button>
              {!region.is_default && (
                <>
                  <button className="icon-btn" title={region.enabled ? 'Deaktivieren' : 'Aktivieren'} onClick={() => toggleRegion(region)}><Power size={14} /></button>
                  <button className="icon-btn" title="Region löschen" onClick={() => deleteRegion(region)}><Trash2 size={14} /></button>
                </>
              )}
            </div>
          </div>

          <table className="player-table">
            <thead>
              <tr><th>Node</th><th>Status</th><th>Server</th><th>CPU</th><th>RAM</th><th>Adresse für Spieler</th><th>Tunnel</th><th>Aktionen</th></tr>
            </thead>
            <tbody>
              {region.nodes.length === 0 ? (
                <tr><td colSpan={8} style={{ textAlign: 'center', padding: 24, color: 'var(--txt-mut)' }}>Noch kein Node in dieser Region.</td></tr>
              ) : region.nodes.map((node) => (
                <tr key={node.id}>
                  <td style={{ fontWeight: 500 }}>{node.name}{node.is_local && <span style={{ marginLeft: 6, fontSize: 12, color: 'var(--txt-mut)' }}>dieser Rechner</span>}</td>
                  <td><StatusBadge status={node.status} /></td>
                  <td>{node.server_count}</td>
                  <td>{usage(node.used_cpu_cores, node.max_cpu_cores, 'Kerne')}</td>
                  <td>{usage(gb(node.used_ram_mb), gb(node.max_ram_mb), 'GB')}</td>
                  <td>{node.public_host ?? '—'}</td>
                  <td>{node.is_local ? '—' : <code>{node.wg_ip}</code>}</td>
                  <td>
                    <div style={{ display: 'flex', gap: 4 }}>
                      <button className="icon-btn" title="Kapazität/Adresse bearbeiten" onClick={() => openNode(region.id, node)}><Pencil size={14} /></button>
                      {!node.is_local && (
                        <>
                          <button className="icon-btn" title="Neue Konfiguration erzeugen" onClick={() => rekey(node)}><KeyRound size={14} /></button>
                          <button className="icon-btn" title={node.status === 'disabled' ? 'Aktivieren' : 'Deaktivieren'} onClick={() => toggleNode(node)}><Power size={14} /></button>
                          <button className="icon-btn" title="Node entfernen" onClick={() => deleteNode(node)}><Trash2 size={14} /></button>
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}

      <Modal title={regionModal?.editing ? `Region bearbeiten — ${regionModal.editing.name}` : 'Region anlegen'} open={!!regionModal} onClose={() => setRegionModal(null)}>
        {!regionModal?.editing && (
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Kürzel</label>
            <input value={regionSlug} onChange={(e) => setRegionSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '-'))} placeholder="de-nbg" style={inputStyle} />
          </div>
        )}
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>Name</label>
          <input value={regionName} onChange={(e) => setRegionName(e.target.value)} placeholder="Nürnberg" style={inputStyle} />
        </div>
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>Beschreibung (optional)</label>
          <input value={regionDesc} onChange={(e) => setRegionDesc(e.target.value)} style={inputStyle} />
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setRegionModal(null)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveRegion} disabled={!regionName || (!regionModal?.editing && !regionSlug)}>Speichern</button>
        </div>
      </Modal>

      <Modal title={orgsModal ? `Organisationen — ${orgsModal.name}` : ''} open={!!orgsModal} onClose={() => setOrgsModal(null)}>
        <p style={{ color: 'var(--txt-mut)', fontSize: 13 }}>
          Diese Organisationen dürfen in der Region Server anlegen und dorthin umziehen. Ein Entzug betrifft keine
          bestehenden Server — sie laufen weiter.
        </p>
        {allOrgs.length === 0 && <p>Noch keine Organisationen.</p>}
        {allOrgs.map((o) => (
          <label key={o.id} style={{ color: 'var(--txt)', display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', padding: '5px 0' }}>
            <input type="checkbox" checked={orgIds.has(o.id)} onChange={() => toggleOrg(o.id)} style={{ width: 'auto', margin: 0, cursor: 'pointer' }} />
            {o.name}
          </label>
        ))}
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setOrgsModal(null)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveOrgs}>Speichern</button>
        </div>
      </Modal>

      <Modal title={nodeModal?.editing ? `Node bearbeiten — ${nodeModal.editing.name}` : 'Node (Slave) anlegen'} open={!!nodeModal} onClose={() => setNodeModal(null)}>
        {!nodeModal?.editing && (
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Name</label>
            <input value={nodeName} onChange={(e) => setNodeName(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '-'))} placeholder="nbg-1" style={inputStyle} />
            <small style={{ color: 'var(--txt-mut)' }}>So heißt auch die Datei, die du danach bekommst: <code>{nodeName || 'name'}.conf</code></small>
          </div>
        )}
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>CPU-Kerne des Rechners (0 = kein Limit)</label>
          <input type="number" min={0} value={nodeCpu} onChange={(e) => setNodeCpu(Number(e.target.value))} style={inputStyle} />
        </div>
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>RAM des Rechners in GB (0 = kein Limit)</label>
          <input type="number" min={0} step={0.5} value={nodeRamGb} onChange={(e) => setNodeRamGb(Number(e.target.value))} style={inputStyle} />
        </div>
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>Adresse für Spieler (Hostname oder IP, optional)</label>
          <input value={nodeHost} onChange={(e) => setNodeHost(e.target.value)} placeholder="nbg1.example.com" style={inputStyle} />
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setNodeModal(null)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveNode} disabled={!nodeModal?.editing && !nodeName}>
            {nodeModal?.editing ? 'Speichern' : 'Anlegen & Konfiguration erzeugen'}
          </button>
        </div>
      </Modal>

      <Modal title={issued ? `Konfiguration für ${issued.nodeName}` : ''} open={!!issued} onClose={() => setIssued(null)}>
        {issued && (
          <>
            <p>
              Diese Datei gibt es <strong>nur jetzt</strong>. Sie enthält den privaten Schlüssel des Slaves — wer sie hat, ist dieser Node.
            </p>
            <ol style={{ paddingLeft: 18, color: 'var(--txt)' }}>
              <li><code>{issued.filename}</code> herunterladen und auf den neuen Rechner kopieren.</li>
              <li>Dort im NexusPanel-Ordner ausführen: <code>sudo ./install.sh slave {issued.filename}</code></li>
              <li>Nach etwa 30 Sekunden steht der Node hier auf „Online“.</li>
            </ol>
            <div className="modal-actions">
              <button className="btn btn-secondary" onClick={() => setIssued(null)}>Schließen</button>
              <button className="btn btn-primary" onClick={() => downloadConfig(issued)}><Download size={14} /> {issued.filename} herunterladen</button>
            </div>
          </>
        )}
      </Modal>
    </AdminPage>
  );
}
