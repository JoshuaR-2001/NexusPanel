import { useEffect, useState } from 'react';
import { BarChart3, Download, FileText } from 'lucide-react';
import { api, showToast } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import './Billing.css';

interface UsageRecord {
  recorded_at: string;
  cpu_cores_used: number;
  ram_mb_used: number;
  container_count: number;
}

interface UsageSummary {
  period_days: number;
  avg_cpu_cores: number;
  max_cpu_cores: number;
  avg_ram_mb: number;
  max_ram_mb: number;
  data_points: number;
}

interface PreviewResponse {
  org_id: number;
  period_days: number;
  usage_summary: {
    avg_cpu_cores: number;
    avg_ram_gb: number;
    avg_container_count: number;
    total_cpu_gb_hours: number;
    total_ram_gb_hours: number;
    total_container_days: number;
  };
  costs: {
    subtotal: number;
    discount_percent: number;
    discount_amount: number;
    total: number;
    currency: string;
  };
}

interface Invoice {
  id: number;
  org_id: number;
  period_start: string;
  period_end: string;
  subtotal: number;
  discount_percent: number;
  discount_amount: number;
  net_amount: number;
  vat_percent: number;
  vat_amount: number;
  total: number;
  currency: string;
  status: string;
  issued_at: string | null;
}

const PERIOD_OPTIONS = [1, 7, 14, 30] as const;

function fmtMoney(value: number, currency = 'EUR'): string {
  return new Intl.NumberFormat('de-DE', { style: 'currency', currency }).format(value);
}

function fmtPeriod(start: string, end: string): string {
  const s = new Date(start);
  const e = new Date(new Date(end).getTime() - 1000);
  const opts: Intl.DateTimeFormatOptions = { day: '2-digit', month: '2-digit', year: 'numeric' };
  return `${s.toLocaleDateString('de-DE', opts)} – ${e.toLocaleDateString('de-DE', opts)}`;
}

export default function Billing() {
  const { currentOrg } = useOrg();
  const orgId = currentOrg?.id ?? 0;

  const [days, setDays] = useState<number>(7);
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [usage, setUsage] = useState<UsageRecord[]>([]);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [pdfBusy, setPdfBusy] = useState<number | null>(null);

  // Billing ist pro Org abschaltbar. Die Sidebar blendet den Eintrag dann aus;
  // dieser Zweig fängt den Direktaufruf per URL oder ein altes Lesezeichen ab.
  // Bewusst ein erklärender Hinweis statt einer stillen Weiterleitung — sonst
  // landet man ohne Grund auf dem Dashboard und rätselt.
  const billingDisabled = currentOrg !== null && !currentOrg.billing_enabled;

  useEffect(() => {
    if (!orgId || billingDisabled) return;
    Promise.all([
      api.get<UsageSummary>(`/api/orgs/${orgId}/billing/summary?days=${days}`),
      // Die Tabelle zeigt nur die jüngsten 50; den ganzen Zeitraum lädt erst der CSV-Export
      api.get<UsageRecord[]>(`/api/orgs/${orgId}/billing/usage?days=${days}&limit=50`),
      api.get<PreviewResponse>(`/api/orgs/${orgId}/billing/preview?days=${days}`),
    ]).then(([s, u, p]) => {
      setSummary(s);
      setUsage(Array.isArray(u) ? u : []);
      setPreview(p);
    }).catch(() => {});
  }, [orgId, days, billingDisabled]);

  useEffect(() => {
    if (!orgId || billingDisabled) return;
    api.get<Invoice[]>(`/api/orgs/${orgId}/billing/invoices`)
      .then((rows) => setInvoices(Array.isArray(rows) ? rows : []))
      .catch(() => {});
  }, [orgId, billingDisabled]);

  async function exportCsv() {
    if (usage.length === 0) return;
    let all: UsageRecord[];
    try {
      all = await api.get<UsageRecord[]>(`/api/orgs/${orgId}/billing/usage?days=${days}`);
    } catch {
      return; // Fehlermeldung zeigt der API-Client schon an
    }
    const header = 'Zeitpunkt,CPU Kerne,RAM MB,Container\n';
    const rows = all.map((r) => `${r.recorded_at},${r.cpu_cores_used},${r.ram_mb_used},${r.container_count}`).join('\n');
    const blob = new Blob([header + rows], { type: 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `usage-${days}d.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function downloadInvoicePdf(inv: Invoice) {
    setPdfBusy(inv.id);
    try {
      // Auth via HttpOnly-Cookie (K7).
      const res = await fetch(`/api/orgs/${inv.org_id}/billing/invoices/${inv.id}/pdf`, {
        credentials: 'include',
      });
      if (!res.ok) {
        showToast('PDF konnte nicht erzeugt werden', 'error');
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const year = new Date(inv.period_start).getFullYear();
      a.download = `NX-${year}-${String(inv.id).padStart(5, '0')}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setPdfBusy(null);
    }
  }

  if (billingDisabled) {
    return (
      <div style={{ maxWidth: 1100 }}>
        <div className="page-header">
          <div>
            <h1>Billing</h1>
            <p>Für diese Organisation nicht aktiviert</p>
          </div>
        </div>
        <div className="section">
          <p style={{ color: 'var(--txt-mut)', lineHeight: 1.6, margin: 0 }}>
            Die Abrechnung ist für <strong>{currentOrg?.name}</strong> deaktiviert.
            Wende dich an den Betreiber, wenn du hier Nutzungsdaten und Rechnungen
            sehen möchtest.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1100 }}>
      <div className="page-header">
        <div>
          <h1>Billing</h1>
          <p>Ressourcennutzung, geschätzte Kosten und Rechnungen</p>
        </div>
        <button className="btn btn-secondary btn-sm" onClick={exportCsv} disabled={usage.length === 0}>
          <Download size={14} /> CSV
        </button>
      </div>

      {/* Zeitraum-Filter */}
      <div className="section" style={{ marginBottom: 16 }}>
        <div className="section-header" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <h2 style={{ fontSize: 15, margin: 0 }}>Kosten der letzten Tage</h2>
          <div style={{ display: 'flex', gap: 6, marginLeft: 'auto' }}>
            {PERIOD_OPTIONS.map((d) => (
              <button
                key={d}
                onClick={() => setDays(d)}
                className={`btn btn-sm ${days === d ? 'btn-primary' : 'btn-secondary'}`}
                style={{ minWidth: 52 }}
              >
                {d}t
              </button>
            ))}
          </div>
        </div>

        {preview ? (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, marginTop: 12 }}>
            <div className="billing-card">
              <span className="billing-label">Geschätzt {days}t</span>
              <span className="billing-value" style={{ color: 'var(--acc)' }}>
                {fmtMoney(preview.costs.total, preview.costs.currency)}
              </span>
            </div>
            <div className="billing-card">
              <span className="billing-label">Zwischensumme</span>
              <span className="billing-value">{fmtMoney(preview.costs.subtotal, preview.costs.currency)}</span>
            </div>
            <div className="billing-card">
              <span className="billing-label">Rabatt ({preview.costs.discount_percent.toFixed(1)}%)</span>
              <span className="billing-value">−{fmtMoney(preview.costs.discount_amount, preview.costs.currency)}</span>
            </div>
            <div className="billing-card">
              <span className="billing-label">Ø RAM</span>
              <span className="billing-value">{preview.usage_summary.avg_ram_gb.toFixed(2)} GB</span>
            </div>
            <div className="billing-card">
              <span className="billing-label">Ø CPU</span>
              <span className="billing-value">{preview.usage_summary.avg_cpu_cores.toFixed(2)} Kerne</span>
            </div>
            <div className="billing-card">
              <span className="billing-label">Ø Container</span>
              <span className="billing-value">{preview.usage_summary.avg_container_count.toFixed(1)}</span>
            </div>
          </div>
        ) : (
          <p className="card-hint" style={{ marginTop: 12 }}>Noch keine Verbrauchsdaten im Zeitraum.</p>
        )}
        <p className="card-hint" style={{ marginTop: 10, fontSize: 11 }}>
          Hochrechnung auf {days} Tag{days === 1 ? '' : 'e'} basierend auf dem Durchschnittsverbrauch der
          vorhandenen Sampler-Daten und den aktuell konfigurierten Preisen. Die tatsächliche Monatsrechnung
          unten weist USt aus und kann bei schwankendem Verbrauch abweichen.
        </p>
      </div>

      {/* Rechnungen */}
      <div className="section">
        <div className="section-header">
          <h2 style={{ fontSize: 15, margin: 0 }}>Rechnungen</h2>
        </div>
        {invoices.length === 0 ? (
          <div className="empty-state">
            <FileText size={40} strokeWidth={1.2} />
            <h3>Noch keine Rechnungen</h3>
            <p>Monatsrechnungen werden automatisch nach Monatsende erstellt.</p>
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="player-table">
              <thead>
                <tr>
                  <th>Nr.</th>
                  <th>Zeitraum</th>
                  <th>Status</th>
                  <th style={{ textAlign: 'right' }}>Netto</th>
                  <th style={{ textAlign: 'right' }}>USt</th>
                  <th style={{ textAlign: 'right' }}>Gesamt</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((inv) => {
                  const year = new Date(inv.period_start).getFullYear();
                  const no = `NX-${year}-${String(inv.id).padStart(5, '0')}`;
                  return (
                    <tr key={inv.id}>
                      <td style={{ fontFamily: 'var(--mono)' }}>{no}</td>
                      <td>{fmtPeriod(inv.period_start, inv.period_end)}</td>
                      <td><span className="role-badge">{inv.status}</span></td>
                      <td style={{ textAlign: 'right' }}>{fmtMoney(inv.net_amount, inv.currency)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtMoney(inv.vat_amount, inv.currency)}</td>
                      <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmtMoney(inv.total, inv.currency)}</td>
                      <td style={{ textAlign: 'right' }}>
                        <button
                          className="btn btn-sm btn-secondary"
                          onClick={() => downloadInvoicePdf(inv)}
                          disabled={pdfBusy === inv.id}
                        >
                          <FileText size={14} /> {pdfBusy === inv.id ? '…' : 'PDF'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Verbrauchs-Historie */}
      <div className="section">
        <div className="section-header">
          <h2 style={{ fontSize: 15, margin: 0 }}>Verbrauchs-Historie ({summary?.data_points ?? 0} Datenpunkte, {days}t)</h2>
        </div>
        {usage.length === 0 ? (
          <div className="empty-state">
            <BarChart3 size={40} strokeWidth={1.2} />
            <h3>Keine Nutzungsdaten</h3>
            <p>Daten werden alle 5 Minuten erfasst sobald Server laufen.</p>
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="player-table">
              <thead>
                <tr>
                  <th>Zeitpunkt</th>
                  <th>CPU (Kerne)</th>
                  <th>RAM (MB)</th>
                  <th>Container</th>
                </tr>
              </thead>
              <tbody>
                {usage.slice(-50).map((r, i) => (
                  <tr key={i}>
                    <td>{new Date(r.recorded_at).toLocaleString('de-DE')}</td>
                    <td>{r.cpu_cores_used}</td>
                    <td>{r.ram_mb_used}</td>
                    <td>{r.container_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
