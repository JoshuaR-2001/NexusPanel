import { useEffect, useState } from 'react';
import { Clock, Plus, Trash2, Edit3, Play, Pause, RotateCw, TestTube } from 'lucide-react';
import { api, showToast } from '../../api/client';
import Modal from '../../components/Modal/Modal';

interface ScheduleItem {
  id: number;
  server_id: number;
  server_name: string | null;
  org_id: number;
  name: string;
  action: string;
  cron_expression: string;
  is_active: boolean;
  last_run: string | null;
  last_status: string | null;
  next_run: string;
  created_at: string | null;
}

interface ServerOption {
  id: number;
  name: string;
}

const CRON_PRESETS = [
  { label: 'Täglich 02:00', value: '0 2 * * *' },
  { label: 'Täglich 08:00', value: '0 8 * * *' },
  { label: 'Mo-Fr 08:00', value: '0 8 * * 1-5' },
  { label: 'Mo-Fr 22:00', value: '0 22 * * 1-5' },
  { label: 'Jede Stunde', value: '0 * * * *' },
  { label: 'Alle 6 Stunden', value: '0 */6 * * *' },
  { label: 'Sonntag 03:00', value: '0 3 * * 0' },
  { label: 'Eigener Ausdruck', value: '' },
];

const ACTIONS = [
  { value: 'start', label: 'Starten' },
  { value: 'stop', label: 'Stoppen' },
  { value: 'restart', label: 'Neustarten' },
  { value: 'backup', label: 'Backup erstellen' },
];

function formatDate(iso: string | null): string {
  if (!iso) return '-';
  return new Date(iso).toLocaleString('de-DE');
}

export default function AdminSchedules() {
  const [schedules, setSchedules] = useState<ScheduleItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [showModal, setShowModal] = useState(false);
  const [editId, setEditId] = useState<number | null>(null);
  const [servers, setServers] = useState<ServerOption[]>([]);
  const [saving, setSaving] = useState(false);

  // Formular-State
  const [form, setForm] = useState({
    server_id: 0,
    name: '',
    action: 'stop',
    cron_expression: '0 2 * * *',
    cron_preset: '0 2 * * *',
    is_active: true,
  });

  function load() {
    setLoading(true);
    api.get<ScheduleItem[]>('/api/admin/schedules')
      .then((data) => setSchedules(Array.isArray(data) ? data : []))
      .catch(() => setSchedules([]))
      .finally(() => setLoading(false));
  }

  useEffect(() => { load(); }, []);

  function loadServers() {
    api.get<ServerOption[]>('/api/admin/servers')
      .then((data) => setServers(Array.isArray(data) ? data : []))
      .catch(() => setServers([]));
  }

  function openCreate() {
    setEditId(null);
    setForm({ server_id: 0, name: '', action: 'stop', cron_expression: '0 2 * * *', cron_preset: '0 2 * * *', is_active: true });
    loadServers();
    setShowModal(true);
  }

  function openEdit(s: ScheduleItem) {
    setEditId(s.id);
    const preset = CRON_PRESETS.find(p => p.value === s.cron_expression)?.value ?? '';
    setForm({
      server_id: s.server_id,
      name: s.name,
      action: s.action,
      cron_expression: s.cron_expression,
      cron_preset: preset,
      is_active: s.is_active,
    });
    loadServers();
    setShowModal(true);
  }

  async function save() {
    setSaving(true);
    try {
      if (editId) {
        await api.put(`/api/admin/schedules/${editId}`, {
          name: form.name,
          action: form.action,
          cron_expression: form.cron_expression,
          is_active: form.is_active,
        });
        showToast('Zeitplan aktualisiert', 'success');
      } else {
        await api.post('/api/admin/schedules', {
          server_id: form.server_id,
          name: form.name,
          action: form.action,
          cron_expression: form.cron_expression,
          is_active: form.is_active,
        });
        showToast('Zeitplan erstellt', 'success');
      }
      setShowModal(false);
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    } finally {
      setSaving(false);
    }
  }

  async function toggleActive(s: ScheduleItem) {
    try {
      await api.put(`/api/admin/schedules/${s.id}`, { is_active: !s.is_active });
      showToast(s.is_active ? 'Zeitplan deaktiviert' : 'Zeitplan aktiviert', 'success');
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    }
  }

  async function deleteSchedule(id: number) {
    if (!confirm('Zeitplan wirklich loeschen?')) return;
    try {
      await api.delete(`/api/admin/schedules/${id}`);
      showToast('Zeitplan geloescht', 'success');
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    }
  }

  async function testSchedule(s: ScheduleItem) {
    try {
      await api.post(`/api/admin/schedules/${s.id}/test`);
      showToast('Zeitplan ausgefuehrt', 'success');
      load();
    } catch {
      // Fehler wird vom API-Client angezeigt
    }
  }

  if (loading) return <div className="empty-state"><p>Laden...</p></div>;

  const actionLabels: Record<string, string> = {
    start: 'Starten',
    stop: 'Stoppen',
    restart: 'Neustarten',
    backup: 'Backup',
  };

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h2 style={{ margin: 0, fontSize: 16 }}>Zeitplaene ({schedules.length})</h2>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={load} style={{ padding: '6px 12px', fontSize: 12 }}>
            <RotateCw size={13} /> Aktualisieren
          </button>
          <button className="btn btn-primary" onClick={openCreate} style={{ padding: '6px 12px', fontSize: 12 }}>
            <Plus size={13} /> Neuer Zeitplan
          </button>
        </div>
      </div>

      {schedules.length === 0 ? (
        <div className="empty-state">
          <Clock size={40} strokeWidth={1.2} />
          <h3>Keine Zeitplaene vorhanden</h3>
          <p>Erstelle Cron-Zeitplaene fuer automatisches Starten, Stoppen oder Backups.</p>
        </div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Server</th>
              <th>Aktion</th>
              <th>Cron</th>
              <th>Naechste Ausfuehrung</th>
              <th>Letzter Lauf</th>
              <th>Status</th>
              <th>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {schedules.map((s) => (
              <tr key={s.id} style={{ opacity: s.is_active ? 1 : 0.5 }}>
                <td style={{ fontWeight: 500 }}>{s.name}</td>
                <td>{s.server_name ?? `#${s.server_id}`}</td>
                <td>
                  <span style={{
                    padding: '2px 8px', borderRadius: 6, fontSize: 12, fontWeight: 500,
                    background: 'rgba(var(--acc-r), .12)', color: 'var(--acc)',
                  }}>
                    {actionLabels[s.action] ?? s.action}
                  </span>
                </td>
                <td style={{ fontFamily: 'var(--mono)', fontSize: 12 }}>{s.cron_expression}</td>
                <td style={{ fontSize: 12 }}>{formatDate(s.next_run)}</td>
                <td style={{ fontSize: 12 }}>{formatDate(s.last_run)}</td>
                <td>
                  {s.last_status && (
                    <span style={{
                      color: s.last_status === 'success' ? 'var(--ok)' : 'var(--err)',
                      fontWeight: 500, fontSize: 12,
                    }}>
                      {s.last_status}
                    </span>
                  )}
                </td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button className="icon-btn" title="Testen" onClick={() => testSchedule(s)}>
                      <TestTube size={14} />
                    </button>
                    <button className="icon-btn" title={s.is_active ? 'Deaktivieren' : 'Aktivieren'} onClick={() => toggleActive(s)}>
                      {s.is_active ? <Pause size={14} /> : <Play size={14} />}
                    </button>
                    <button className="icon-btn" title="Bearbeiten" onClick={() => openEdit(s)}>
                      <Edit3 size={14} />
                    </button>
                    <button className="icon-btn" title="Loeschen" onClick={() => deleteSchedule(s.id)}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {/* Erstellen/Bearbeiten Modal */}
      <Modal title={editId ? 'Zeitplan bearbeiten' : 'Neuer Zeitplan'} open={showModal} onClose={() => setShowModal(false)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {!editId && (
            <label className="form-label">
              Server
              <select
                className="form-input"
                value={form.server_id}
                onChange={(e) => setForm({ ...form, server_id: Number(e.target.value) })}
              >
                <option value={0}>Server waehlen...</option>
                {servers.map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </label>
          )}

          <label className="form-label">
            Name
            <input
              className="form-input"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="z.B. Nachtabschaltung"
            />
          </label>

          <label className="form-label">
            Aktion
            <select className="form-input" value={form.action} onChange={(e) => setForm({ ...form, action: e.target.value })}>
              {ACTIONS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
            </select>
          </label>

          <label className="form-label">
            Zeitplan (Cron)
            <select
              className="form-input"
              value={form.cron_preset}
              onChange={(e) => {
                const val = e.target.value;
                setForm({ ...form, cron_preset: val, cron_expression: val || form.cron_expression });
              }}
            >
              {CRON_PRESETS.map((p) => (
                <option key={p.label} value={p.value}>{p.label}{p.value ? ` (${p.value})` : ''}</option>
              ))}
            </select>
          </label>

          {form.cron_preset === '' && (
            <label className="form-label">
              Cron-Ausdruck
              <input
                className="form-input"
                value={form.cron_expression}
                onChange={(e) => setForm({ ...form, cron_expression: e.target.value })}
                placeholder="0 2 * * 1-5"
                style={{ fontFamily: 'var(--mono)' }}
              />
              <span style={{ fontSize: 11, color: 'var(--txt-mut)' }}>
                Format: Minute Stunde Tag Monat Wochentag (0=So, 1=Mo, ..., 6=Sa)
              </span>
            </label>
          )}

          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={form.is_active}
              onChange={(e) => setForm({ ...form, is_active: e.target.checked })}
            />
            <span style={{ fontSize: 13 }}>Aktiv</span>
          </label>

          <button
            className="btn btn-primary"
            onClick={save}
            disabled={saving || (!editId && !form.server_id) || !form.name || !form.cron_expression}
          >
            {saving ? 'Wird gespeichert...' : editId ? 'Speichern' : 'Erstellen'}
          </button>
        </div>
      </Modal>
    </div>
  );
}
