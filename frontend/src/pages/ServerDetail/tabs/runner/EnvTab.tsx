import { useCallback, useEffect, useState } from 'react';
import { Eye, EyeOff, Plus, Trash2, Save, Loader } from 'lucide-react';
import { api, showToast } from '../../../../api/client';

interface RunnerEnv {
  id: number;
  key: string;
  value: string;
  is_secret: boolean;
}

interface Props {
  orgId: string;
  serverId: string;
}

const SECRET_MASK = '••••••';

interface EditableRow {
  key: string;
  value: string;
  is_secret: boolean;
  // True wenn der Wert noch maskiert ist (Server hat Secret nicht enthüllt) —
  // dann beim Speichern nicht überschreiben (Backend übernimmt Maske → behält alten Wert)
  masked: boolean;
  // Sichtbarkeits-Toggle im UI
  reveal: boolean;
}

export default function EnvTab({ orgId, serverId }: Props) {
  const [rows, setRows] = useState<EditableRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  const base = `/api/orgs/${orgId}/servers/${serverId}/runner`;

  const loadEnvs = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.get<RunnerEnv[]>(`${base}/env`);
      setRows(
        list.map((e) => ({
          key: e.key,
          value: e.value,
          is_secret: e.is_secret,
          masked: e.is_secret && e.value === SECRET_MASK,
          reveal: false,
        })),
      );
      setDirty(false);
    } catch {
      /* Toast vom Client */
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => {
    loadEnvs();
  }, [loadEnvs]);

  function updateRow(idx: number, patch: Partial<EditableRow>) {
    setRows((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
    setDirty(true);
  }

  function addRow() {
    setRows((prev) => [...prev, { key: '', value: '', is_secret: false, masked: false, reveal: true }]);
    setDirty(true);
  }

  function deleteRow(idx: number) {
    setRows((prev) => prev.filter((_, i) => i !== idx));
    setDirty(true);
  }

  function toggleSecret(idx: number) {
    setRows((prev) => prev.map((r, i) => {
      if (i !== idx) return r;
      const becoming_secret = !r.is_secret;
      return {
        ...r,
        is_secret: becoming_secret,
        // Beim Aktivieren: Wert kommt klar aus dem Eingabefeld → nicht maskiert
        masked: false,
        reveal: becoming_secret ? false : true,
      };
    }));
    setDirty(true);
  }

  async function revealSecret(idx: number) {
    const row = rows[idx];
    if (!row.is_secret || !row.masked) {
      // Lokaler Toggle reicht
      updateRow(idx, { reveal: !row.reveal });
      return;
    }
    // Wert vom Server holen (mit reveal=true)
    try {
      const list = await api.get<RunnerEnv[]>(`${base}/env`, { params: { reveal: '1' } });
      const found = list.find((e) => e.key === row.key);
      if (found) {
        setRows((prev) => prev.map((r, i) => (i === idx ? { ...r, value: found.value, masked: false, reveal: true } : r)));
      }
    } catch {
      /* Toast — zB fehlende Permission */
    }
  }

  async function save() {
    // Validierung: Keys nicht leer, eindeutig
    const keys = rows.map((r) => r.key.trim());
    if (keys.some((k) => !k)) {
      showToast('Schlüssel dürfen nicht leer sein', 'error');
      return;
    }
    const dup = keys.find((k, i) => keys.indexOf(k) !== i);
    if (dup) {
      showToast(`Doppelter Schlüssel: ${dup}`, 'error');
      return;
    }
    setSaving(true);
    try {
      // Bei masked=true Wert als SECRET_MASK schicken — Backend behält Original
      const items = rows.map((r) => ({
        key: r.key.trim(),
        value: r.masked ? SECRET_MASK : r.value,
        is_secret: r.is_secret,
      }));
      await api.put(`${base}/env`, { items });
      showToast('Umgebungsvariablen gespeichert — wirksam nach „Neu erstellen“ (ein Neustart reicht nicht).', 'success');
      // Reload, damit IDs/Server-State synchron sind
      await loadEnvs();
    } catch {
      /* Toast vom Client */
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return <div className="empty-state"><Loader className="spin" size={20} /><p>Variablen werden geladen…</p></div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
          {rows.length} Variable(n) · {rows.filter((r) => r.is_secret).length} als Secret markiert
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary btn-sm" onClick={addRow}>
            <Plus size={14} /> Variable
          </button>
          <button className="btn btn-primary btn-sm" onClick={save} disabled={!dirty || saving}>
            <Save size={14} /> {saving ? 'Speichere…' : 'Speichern'}
          </button>
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="empty-state">
          <p>Keine Variablen definiert. Lege eine an, um sie im Container verfügbar zu machen.</p>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {/* Header */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: '220px 1fr 80px 40px',
              gap: 8,
              padding: '6px 10px',
              fontSize: 11,
              fontWeight: 600,
              color: 'var(--txt-mut)',
              textTransform: 'uppercase',
            }}
          >
            <div>Schlüssel</div>
            <div>Wert</div>
            <div style={{ textAlign: 'center' }}>Secret</div>
            <div></div>
          </div>
          {rows.map((row, idx) => (
            <div
              key={idx}
              style={{
                display: 'grid',
                gridTemplateColumns: '220px 1fr 80px 40px',
                gap: 8,
                alignItems: 'center',
                padding: '6px 10px',
                background: 'var(--surface)',
                border: '1px solid var(--line)',
                borderRadius: 6,
              }}
            >
              <input
                value={row.key}
                onChange={(e) => updateRow(idx, { key: e.target.value })}
                placeholder="API_TOKEN"
                style={{ fontSize: 13, fontFamily: 'var(--mono)', padding: '6px 8px', borderRadius: 4, border: '1px solid var(--line)', background: 'var(--bg-0)' }}
              />
              <div style={{ display: 'flex', gap: 4 }}>
                <input
                  type={row.is_secret && !row.reveal ? 'password' : 'text'}
                  value={row.masked && !row.reveal ? SECRET_MASK : row.value}
                  onChange={(e) => updateRow(idx, { value: e.target.value, masked: false })}
                  placeholder="Wert"
                  style={{ flex: 1, fontSize: 13, fontFamily: 'var(--mono)', padding: '6px 8px', borderRadius: 4, border: '1px solid var(--line)', background: 'var(--bg-0)' }}
                />
                {row.is_secret && (
                  <button
                    className="icon-btn"
                    title={row.reveal ? 'Verbergen' : 'Anzeigen'}
                    onClick={() => revealSecret(idx)}
                  >
                    {row.reveal ? <EyeOff size={14} /> : <Eye size={14} />}
                  </button>
                )}
              </div>
              <button
                className="icon-btn"
                title={row.is_secret ? 'Ist Secret — klicken zum Entfernen' : 'Als Secret markieren'}
                onClick={() => toggleSecret(idx)}
                style={{
                  background: row.is_secret ? 'var(--acc)' : 'transparent',
                  color: row.is_secret ? 'white' : 'var(--txt)',
                  border: '1px solid var(--line)',
                  borderRadius: 4,
                  margin: '0 auto',
                }}
              >
                {row.is_secret ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
              <button className="icon-btn" title="Löschen" onClick={() => deleteRow(idx)}>
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
