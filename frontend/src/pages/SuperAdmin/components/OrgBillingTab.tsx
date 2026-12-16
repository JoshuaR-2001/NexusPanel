import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Save, Percent } from 'lucide-react';
import { api, showToast } from '../../../api/client';

interface GlobalSettings {
  price_per_ram_gb_hour: number;
  price_per_cpu_core_hour: number;
  price_per_container_hour: number;
  min_price_per_day: number;
  max_price_per_day: number;
  global_discount_percent: number;
}

interface OrgSettings {
  org_id: number;
  price_per_ram_gb_hour: number | null;
  price_per_cpu_core_hour: number | null;
  price_per_container_hour: number | null;
  min_price_per_day: number | null;
  max_price_per_day: number | null;
  discount_percent: number;
}

/** Eingabefeld für einen optionalen Override — leer = globaler Wert gilt. */
function OverrideField({
  label, unit, value, globalValue, step, onChange,
}: {
  label: string;
  unit: string;
  value: string;
  globalValue: number;
  step: string;
  onChange: (v: string) => void;
}) {
  return (
    <div className="form-group">
      <label>
        {label}
        <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>{unit}</span>
      </label>
      <input
        type="number"
        step={step}
        min="0"
        value={value}
        placeholder={`global: ${globalValue}`}
        onChange={(e) => onChange(e.target.value)}
      />
      <div className="hint">
        {value === '' ? `Nutzt globalen Wert (${globalValue})` : 'Org-Override aktiv'}
      </div>
    </div>
  );
}

export default function OrgBillingTab({ orgId }: { orgId: number }) {
  const [globals, setGlobals] = useState<GlobalSettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  // Overrides als String — '' bedeutet "globalen Wert nutzen"
  const [ram, setRam] = useState('');
  const [cpu, setCpu] = useState('');
  const [container, setContainer] = useState('');
  const [minDay, setMinDay] = useState('');
  const [maxDay, setMaxDay] = useState('');
  const [discount, setDiscount] = useState('0');

  useEffect(() => {
    Promise.all([
      api.get<GlobalSettings>('/api/admin/billing/settings'),
      api.get<OrgSettings>(`/api/orgs/${orgId}/billing/settings`),
    ])
      .then(([g, o]) => {
        setGlobals(g);
        setRam(o.price_per_ram_gb_hour !== null ? String(o.price_per_ram_gb_hour) : '');
        setCpu(o.price_per_cpu_core_hour !== null ? String(o.price_per_cpu_core_hour) : '');
        setContainer(o.price_per_container_hour !== null ? String(o.price_per_container_hour) : '');
        setMinDay(o.min_price_per_day !== null ? String(o.min_price_per_day) : '');
        setMaxDay(o.max_price_per_day !== null ? String(o.max_price_per_day) : '');
        setDiscount(String(o.discount_percent ?? 0));
      })
      .catch(() => setError('Billing-Einstellungen konnten nicht geladen werden'));
  }, [orgId]);

  async function save() {
    const parsed = (v: string) => (v.trim() === '' ? null : Number(v));
    const discountNum = Number(discount) || 0;
    if (discountNum < 0 || discountNum > 100) {
      showToast('Rabatt muss zwischen 0 und 100 % liegen', 'error');
      return;
    }
    setSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/billing/settings`, {
        price_per_ram_gb_hour: parsed(ram),
        price_per_cpu_core_hour: parsed(cpu),
        price_per_container_hour: parsed(container),
        min_price_per_day: parsed(minDay),
        max_price_per_day: parsed(maxDay),
        discount_percent: discountNum,
      });
      showToast('Org-Billing gespeichert', 'success');
    } catch {
      showToast('Fehler beim Speichern', 'error');
    } finally {
      setSaving(false);
    }
  }

  if (error)
    return (
      <div className="section">
        <p style={{ color: 'var(--err)' }}>{error}</p>
      </div>
    );
  if (!globals)
    return (
      <div className="section">
        <p>Lade...</p>
      </div>
    );

  return (
    <div className="section">
      <p style={{ color: 'var(--txt-mut)', marginTop: 0, fontSize: 13 }}>
        Org-spezifische <strong>Stundenpreise</strong> und <strong>Rabatt</strong>. Leere Felder nutzen die{' '}
        <Link to="/admin/system/billing" style={{ color: 'var(--acc)' }}>
          globalen Billing-Defaults
        </Link>. Nur Super-Admins können hier speichern.
      </p>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 16, marginTop: 16 }}>
        <OverrideField
          label="RAM-Preis" unit="€ pro GB und Stunde" step="0.0001"
          value={ram} globalValue={globals.price_per_ram_gb_hour} onChange={setRam}
        />
        <OverrideField
          label="CPU-Preis" unit="€ pro Kern und Stunde" step="0.0001"
          value={cpu} globalValue={globals.price_per_cpu_core_hour} onChange={setCpu}
        />
        <OverrideField
          label="Container-Preis" unit="€ pro Container und Stunde" step="0.0001"
          value={container} globalValue={globals.price_per_container_hour} onChange={setContainer}
        />
        <OverrideField
          label="Mindestpreis" unit="€ pro Tag" step="0.10"
          value={minDay} globalValue={globals.min_price_per_day} onChange={setMinDay}
        />
        <OverrideField
          label="Maximalpreis" unit="€ pro Tag" step="1.00"
          value={maxDay} globalValue={globals.max_price_per_day} onChange={setMaxDay}
        />
        <div className="form-group">
          <label>
            <Percent size={12} style={{ verticalAlign: 'middle', marginRight: 4 }} />
            Org-Rabatt
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>
              in % — überschreibt den globalen Rabatt ({globals.global_discount_percent} %)
            </span>
          </label>
          <input
            type="number"
            step="1"
            min="0"
            max="100"
            value={discount}
            onChange={(e) => setDiscount(e.target.value)}
          />
          <div className="hint">Wird auf jede Rechnung dieser Org angewendet</div>
        </div>
      </div>

      <div style={{ marginTop: 20 }}>
        <button className="btn btn-primary" onClick={save} disabled={saving}>
          <Save size={16} /> {saving ? 'Speichern...' : 'Org-Billing speichern'}
        </button>
      </div>
    </div>
  );
}
