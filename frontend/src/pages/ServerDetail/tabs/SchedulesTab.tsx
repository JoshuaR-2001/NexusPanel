import { useEffect, useState } from 'react';
import { Clock, Plus, Trash2, Edit3, Play, Pause, RefreshCw } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import Modal from '../../../components/Modal/Modal';

type ScheduleItem = {
  id: number;
  server_id: number;
  org_id: number;
  name: string;
  action: string;
  cron_expression: string;
  is_active: boolean;
  last_run: string | null;
  last_status: string | null;
  last_error: string | null;
  next_run: string;
  created_at: string | null;
};

type Props = {
  orgId: string;
  serverId: string;
};

const ACTIONS = [
  { value: 'start', label: 'Starten' },
  { value: 'stop', label: 'Stoppen' },
  { value: 'restart', label: 'Neustarten' },
  { value: 'backup', label: 'Backup erstellen' },
];

const ACTION_LABELS: Record<string, string> = {
  start: 'Starten',
  stop: 'Stoppen',
  restart: 'Neustarten',
  backup: 'Backup',
};

// Wochentage in Cron-Notation (0 = Sonntag), Anzeige beginnt bei Montag.
const WEEKDAYS = [
  { cron: 1, label: 'Mo' },
  { cron: 2, label: 'Di' },
  { cron: 3, label: 'Mi' },
  { cron: 4, label: 'Do' },
  { cron: 5, label: 'Fr' },
  { cron: 6, label: 'Sa' },
  { cron: 0, label: 'So' },
];

// Lokale Uhrzeit (HH:MM) + Wochentage → Cron-Ausdruck in UTC.
// Der Scheduler im Backend wertet Cron-Ausdruecke in UTC aus; beim
// Umrechnen kann sich der Wochentag um einen Tag verschieben.
function buildCron(time: string, days: number[]): string {
  const [h, m] = time.split(':').map(Number);
  const local = new Date();
  local.setHours(h, m, 0, 0);
  const utcH = local.getUTCHours();
  const utcM = local.getUTCMinutes();
  // Tagesverschiebung: faellt die UTC-Zeit auf den Vortag/Folgetag?
  const dayShift = Math.round(
    (Date.UTC(local.getUTCFullYear(), local.getUTCMonth(), local.getUTCDate()) -
      Date.UTC(local.getFullYear(), local.getMonth(), local.getDate())) / 86400000,
  );
  if (days.length === 0 || days.length === 7) {
    return `${utcM} ${utcH} * * *`;
  }
  const shifted = days.map((d) => (((d + dayShift) % 7) + 7) % 7).sort((a, b) => a - b);
  return `${utcM} ${utcH} * * ${shifted.join(',')}`;
}

// Einfache Cron-Ausdruecke (m h * * dow) fuer die Anzeige zurueck in
// lokale Zeit uebersetzen. Komplexere Ausdruecke werden roh angezeigt.
function describeCron(cron: string): string {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5 || parts[2] !== '*' || parts[3] !== '*') return cron;
  const m = Number(parts[0]);
  const h = Number(parts[1]);
  if (!Number.isInteger(m) || !Number.isInteger(h)) return cron;

  const utc = new Date();
  utc.setUTCHours(h, m, 0, 0);
  const timeStr = utc.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  const dayShift = Math.round(
    (Date.UTC(utc.getFullYear(), utc.getMonth(), utc.getDate()) -
      Date.UTC(utc.getUTCFullYear(), utc.getUTCMonth(), utc.getUTCDate())) / 86400000,
  );

  if (parts[4] === '*') return `Täglich um ${timeStr}`;
  const dows = parts[4].split(',').map(Number);
  if (dows.some((d) => !Number.isInteger(d))) return cron;
  const names = dows
    .map((d) => ((((d + dayShift) % 7) + 7) % 7))
    .map((d) => WEEKDAYS.find((w) => w.cron === d)?.label ?? String(d));
  return `${names.join(', ')} um ${timeStr}`;
}

function formatDate(iso: string | null): string {
  if (!iso) return '–';
  return new Date(iso).toLocaleString('de-DE');
}

export default function SchedulesTab({ orgId, serverId }: Props) {
  const [schedules, setSchedules] = useState<ScheduleItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [showModal, setShowModal] = useState(false);
  const [editId, setEditId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  // Formular-State
  const [form, setForm] = useState({
    name: '',
    action: 'stop',
    time: '22:00',
    days: [] as number[],
    expert: false,
    cron_expression: '',
    is_active: true,
  });

  const base = `/api/orgs/${orgId}/servers/${serverId}/schedules`;

  async function load() {
    setLoading(true);
    try {
      const res = await api.get<ScheduleItem[]>(base);
      setSchedules(Array.isArray(res) ? res : []);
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

  function openCreate() {
    setEditId(null);
    setForm({ name: '', action: 'stop', time: '22:00', days: [], expert: false, cron_expression: '', is_active: true });
    setShowModal(true);
  }

  function openEdit(s: ScheduleItem) {
    setEditId(s.id);
    // Bestehende Ausdruecke werden im Experten-Modus bearbeitet —
    // eine verlustfreie Rueckuebersetzung in das einfache Formular ist
    // nicht fuer jeden Cron-Ausdruck moeglich.
    setForm({
      name: s.name,
      action: s.action,
      time: '22:00',
      days: [],
      expert: true,
      cron_expression: s.cron_expression,
      is_active: s.is_active,
    });
    setShowModal(true);
  }

  function toggleDay(d: number) {
    setForm((f) => ({
      ...f,
      days: f.days.includes(d) ? f.days.filter((x) => x !== d) : [...f.days, d],
    }));
  }

  async function save() {
    const cron = form.expert ? form.cron_expression : buildCron(form.time, form.days);
    setSaving(true);
    try {
      if (editId) {
        await api.put(`${base}/${editId}`, {
          name: form.name,
          action: form.action,
          cron_expression: cron,
          is_active: form.is_active,
        });
        showToast('Zeitplan aktualisiert', 'success');
      } else {
        await api.post(base, {
          name: form.name,
          action: form.action,
          cron_expression: cron,
          is_active: form.is_active,
        });
        showToast('Zeitplan erstellt', 'success');
      }
      setShowModal(false);
      await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setSaving(false);
    }
  }

  async function toggleActive(s: ScheduleItem) {
    setBusyId(s.id);
    try {
      await api.put(`${base}/${s.id}`, { is_active: !s.is_active });
      showToast(s.is_active ? 'Zeitplan deaktiviert' : 'Zeitplan aktiviert', 'success');
      await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setBusyId(null);
    }
  }

  async function deleteSchedule(id: number) {
    if (!confirm('Zeitplan wirklich löschen?')) return;
    setBusyId(id);
    try {
      await api.delete(`${base}/${id}`);
      showToast('Zeitplan gelöscht', 'success');
      await load();
    } catch {
      // Toast vom API-Client
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="section">
      <div className="section-header">
        <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Clock size={20} /> Zeitpläne
        </h2>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary btn-sm" onClick={load} disabled={loading} title="Liste neu laden">
            <RefreshCw size={14} style={{ animation: loading ? 'spin 0.7s linear infinite' : undefined }} />
            {loading ? 'Lädt…' : 'Aktualisieren'}
          </button>
          <button className="btn btn-primary btn-sm" onClick={openCreate}>
            <Plus size={14} /> Neuer Zeitplan
          </button>
        </div>
      </div>

      {loading && schedules.length === 0 ? (
        <div className="empty-state">
          <p>Lade Zeitpläne…</p>
        </div>
      ) : schedules.length === 0 ? (
        <div className="empty-state">
          <Clock size={32} style={{ opacity: 0.4, marginBottom: 8 }} />
          <p>Noch keine Zeitpläne vorhanden.</p>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Erstelle einen Zeitplan, um den Server automatisch zu starten oder zu stoppen — z.&nbsp;B. abends aus, morgens an.
          </p>
        </div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Aktion</th>
              <th>Zeitplan</th>
              <th>Nächste Ausführung</th>
              <th>Letzter Lauf</th>
              <th>Status</th>
              <th style={{ width: 140 }}>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {schedules.map((s) => (
              <tr key={s.id} style={{ opacity: s.is_active ? 1 : 0.5 }}>
                <td style={{ fontWeight: 500 }}>{s.name}</td>
                <td>
                  <span
                    style={{
                      padding: '2px 8px',
                      borderRadius: 6,
                      fontSize: 12,
                      fontWeight: 500,
                      background: 'rgba(var(--acc-r), .12)',
                      color: 'var(--acc)',
                    }}
                  >
                    {ACTION_LABELS[s.action] ?? s.action}
                  </span>
                </td>
                <td>
                  {describeCron(s.cron_expression)}
                  <div style={{ fontFamily: 'var(--mono)', fontSize: 11, color: 'var(--txt-mut)' }}>
                    {s.cron_expression} (UTC)
                  </div>
                </td>
                <td style={{ fontSize: 12 }}>{s.is_active ? formatDate(s.next_run) : '–'}</td>
                <td style={{ fontSize: 12 }}>{formatDate(s.last_run)}</td>
                <td>
                  {s.last_status && (
                    <span
                      style={{
                        color: s.last_status === 'success' ? 'var(--ok)' : 'var(--err)',
                        fontWeight: 500,
                        fontSize: 12,
                      }}
                    >
                      {s.last_status === 'success' ? 'Erfolgreich' : 'Fehler'}
                    </span>
                  )}
                  {s.last_status === 'failed' && s.last_error && (
                    <div style={{ fontSize: 11, color: 'var(--err)', marginTop: 2 }}>{s.last_error}</div>
                  )}
                </td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      className="icon-btn"
                      title={s.is_active ? 'Deaktivieren' : 'Aktivieren'}
                      onClick={() => toggleActive(s)}
                      disabled={busyId === s.id}
                    >
                      {s.is_active ? <Pause size={14} /> : <Play size={14} />}
                    </button>
                    <button className="icon-btn" title="Bearbeiten" onClick={() => openEdit(s)} disabled={busyId === s.id}>
                      <Edit3 size={14} />
                    </button>
                    <button className="icon-btn" title="Löschen" onClick={() => deleteSchedule(s.id)} disabled={busyId === s.id}>
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Modal title={editId ? 'Zeitplan bearbeiten' : 'Neuer Zeitplan'} open={showModal} onClose={() => setShowModal(false)}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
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
              {ACTIONS.map((a) => (
                <option key={a.value} value={a.value}>
                  {a.label}
                </option>
              ))}
            </select>
          </label>

          {!form.expert ? (
            <>
              <label className="form-label">
                Uhrzeit (lokale Zeit)
                <input
                  type="time"
                  className="form-input"
                  value={form.time}
                  onChange={(e) => setForm({ ...form, time: e.target.value })}
                />
              </label>

              <div className="form-label">
                Wochentage (keine Auswahl = täglich)
                <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
                  {WEEKDAYS.map((w) => (
                    <button
                      key={w.cron}
                      type="button"
                      className={form.days.includes(w.cron) ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm'}
                      onClick={() => toggleDay(w.cron)}
                      style={{ minWidth: 40, padding: '4px 8px' }}
                    >
                      {w.label}
                    </button>
                  ))}
                </div>
              </div>

              <span style={{ fontSize: 11, color: 'var(--txt-mut)' }}>
                Vorschau: {describeCron(buildCron(form.time, form.days))}
              </span>
            </>
          ) : (
            <label className="form-label">
              Cron-Ausdruck (UTC)
              <input
                className="form-input"
                value={form.cron_expression}
                onChange={(e) => setForm({ ...form, cron_expression: e.target.value })}
                placeholder="0 2 * * 1-5"
                style={{ fontFamily: 'var(--mono)' }}
              />
              <span style={{ fontSize: 11, color: 'var(--txt-mut)' }}>
                Format: Minute Stunde Tag Monat Wochentag (0=So … 6=Sa), Zeiten in UTC
              </span>
            </label>
          )}

          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={form.expert}
              onChange={(e) => setForm({ ...form, expert: e.target.checked })}
            />
            <span style={{ fontSize: 13 }}>Experten-Modus (Cron-Ausdruck direkt eingeben)</span>
          </label>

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
            disabled={saving || !form.name || (form.expert && !form.cron_expression)}
          >
            {saving ? 'Wird gespeichert…' : editId ? 'Speichern' : 'Erstellen'}
          </button>
        </div>
      </Modal>
    </div>
  );
}
