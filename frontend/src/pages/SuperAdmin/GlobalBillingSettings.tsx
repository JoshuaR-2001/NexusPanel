import { useState, useEffect } from 'react';
import { Save, Info, Calculator } from 'lucide-react';
import { api } from '../../api/client';

interface BillingSettings {
  id: number;
  price_per_ram_gb_hour: number;
  price_per_cpu_core_hour: number;
  price_per_container_hour: number;
  min_price_per_day: number;
  max_price_per_day: number;
  global_discount_percent: number;
  vat_percent: number;
}

export default function GlobalBillingSettings() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  // Form state — Stundenpreise
  const [priceRam, setPriceRam] = useState(0.001);
  const [priceCpu, setPriceCpu] = useState(0.001);
  const [priceContainer, setPriceContainer] = useState(0.004);
  const [minPrice, setMinPrice] = useState(0.50);
  const [maxPrice, setMaxPrice] = useState(20.00);
  const [discount, setDiscount] = useState(0);
  const [vat, setVat] = useState(19);

  useEffect(() => {
    loadData();
  }, []);

  async function loadData() {
    try {
      setLoading(true);
      const data = await api.get<BillingSettings>('/api/admin/billing/settings');
      setPriceRam(data.price_per_ram_gb_hour);
      setPriceCpu(data.price_per_cpu_core_hour);
      setPriceContainer(data.price_per_container_hour);
      setMinPrice(data.min_price_per_day);
      setMaxPrice(data.max_price_per_day);
      setDiscount(data.global_discount_percent);
      setVat(data.vat_percent);
      setError('');
    } catch {
      setError('Fehler beim Laden der Einstellungen');
    } finally {
      setLoading(false);
    }
  }

  async function saveSettings() {
    try {
      setSaving(true);
      setError('');

      // Validierung
      if (minPrice >= maxPrice) {
        throw new Error('Mindestpreis muss kleiner als Maximalpreis sein');
      }
      if (discount < 0 || discount > 100) {
        throw new Error('Rabatt muss zwischen 0 und 100% liegen');
      }
      if (priceRam < 0 || priceCpu < 0 || priceContainer < 0) {
        throw new Error('Preise dürfen nicht negativ sein');
      }

      await api.put('/api/admin/billing/settings', {
        price_per_ram_gb_hour: priceRam,
        price_per_cpu_core_hour: priceCpu,
        price_per_container_hour: priceContainer,
        min_price_per_day: minPrice,
        max_price_per_day: maxPrice,
        global_discount_percent: discount,
        vat_percent: vat,
      });

      setSuccess('Einstellungen gespeichert');
      setTimeout(() => setSuccess(''), 3000);
    } catch (err) {
      setError((err as Error).message || 'Fehler beim Speichern');
    } finally {
      setSaving(false);
    }
  }

  // Kostenrechner: Stundenpreise × 24 h = Tageskosten, gedeckelt, Rabatt
  function calculateCosts(ramGb: number, cpuCores: number, containerCount: number): { perHour: number; subtotal: number; discount: number; total: number } {
    const perHour = ramGb * priceRam + cpuCores * priceCpu + containerCount * priceContainer;
    const baseSubtotal = perHour * 24;
    const limitedSubtotal = Math.max(Math.min(baseSubtotal, maxPrice), minPrice);
    const discountAmount = limitedSubtotal * (discount / 100);
    return {
      perHour,
      subtotal: limitedSubtotal,
      discount: discountAmount,
      total: limitedSubtotal - discountAmount,
    };
  }

  if (loading) {
    return (
      <div className="section">
        <div className="empty-state"><p>Laden...</p></div>
      </div>
    );
  }

  const demoCosts = calculateCosts(4, 2, 3);

  return (
    <div className="section">
      <div className="section-header">
        <h2 style={{ fontSize: 15, margin: 0 }}>Globale Billing-Defaults (Stundenpreise)</h2>
        <span style={{ color: 'var(--txt-mut)', fontSize: 12 }}>Org-spezifische Overrides und Rabatte: Org-Detail → Tab „Billing"</span>
      </div>

      {error && <div className="login-error" style={{ marginBottom: 12 }}>{error}</div>}
      {success && <div style={{ color: 'var(--ok)', marginBottom: 12 }}>✓ {success}</div>}

      {/* Einstellungsformular */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 16, marginBottom: 32 }}>
        {/* RAM Preis */}
        <div className="form-group">
          <label>
            RAM-Preis
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>€ pro GB und Stunde</span>
          </label>
          <input
            type="number"
            step="0.0001"
            min="0"
            value={priceRam}
            onChange={(e) => setPriceRam(Number(e.target.value))}
          />
          <div className="hint">= {(priceRam * 24).toFixed(3)} € pro GB/Tag · {(priceRam * 24 * 30).toFixed(2)} € pro GB/Monat</div>
        </div>

        {/* CPU Preis */}
        <div className="form-group">
          <label>
            CPU-Preis
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>€ pro Kern und Stunde</span>
          </label>
          <input
            type="number"
            step="0.0001"
            min="0"
            value={priceCpu}
            onChange={(e) => setPriceCpu(Number(e.target.value))}
          />
          <div className="hint">= {(priceCpu * 24).toFixed(3)} € pro Kern/Tag · {(priceCpu * 24 * 30).toFixed(2)} € pro Kern/Monat</div>
        </div>

        {/* Container Preis */}
        <div className="form-group">
          <label>
            Container-Preis
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>€ pro Container und Stunde</span>
          </label>
          <input
            type="number"
            step="0.0001"
            min="0"
            value={priceContainer}
            onChange={(e) => setPriceContainer(Number(e.target.value))}
          />
          <div className="hint">= {(priceContainer * 24).toFixed(3)} € pro Container/Tag</div>
        </div>

        {/* Mindestpreis */}
        <div className="form-group">
          <label>
            Mindestpreis
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>pro Tag</span>
          </label>
          <input
            type="number"
            step="0.10"
            min="0"
            value={minPrice}
            onChange={(e) => setMinPrice(Number(e.target.value))}
          />
          <div className="hint">Tageskosten mindestens {minPrice.toFixed(2)} €</div>
        </div>

        {/* Maximalpreis */}
        <div className="form-group">
          <label>
            Maximalpreis
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>pro Tag</span>
          </label>
          <input
            type="number"
            step="1.00"
            min="0"
            value={maxPrice}
            onChange={(e) => setMaxPrice(Number(e.target.value))}
          />
          <div className="hint">Tageskosten maximal {maxPrice.toFixed(2)} €</div>
        </div>

        {/* Rabatt */}
        <div className="form-group">
          <label>
            Globaler Rabatt
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>in % — gilt wenn kein Org-Rabatt gesetzt ist</span>
          </label>
          <input
            type="number"
            step="1"
            min="0"
            max="100"
            value={discount}
            onChange={(e) => setDiscount(Number(e.target.value))}
          />
          <div className="hint">Org-spezifischer Rabatt überschreibt diesen Wert</div>
        </div>

        {/* USt */}
        <div className="form-group">
          <label>
            Umsatzsteuer
            <span style={{ color: 'var(--txt-mut)', fontSize: 12, display: 'block' }}>in %</span>
          </label>
          <input
            type="number"
            step="1"
            min="0"
            max="100"
            value={vat}
            onChange={(e) => setVat(Number(e.target.value))}
          />
          <div className="hint">Wird auf den Netto-Betrag aufgeschlagen</div>
        </div>
      </div>

      {/* Kalkulation Beispiel */}
      <div style={{ background: 'var(--surface)', padding: 16, borderRadius: 8, marginBottom: 24, border: '1px solid var(--line)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
          <Calculator size={16} />
          <h3 style={{ margin: 0, fontSize: 14 }}>Beispielrechnung: 4 GB RAM, 2 Kerne, 3 Container</h3>
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--line)' }}>
          <span style={{ fontSize: 14 }}>Pro Stunde</span>
          <span style={{ fontWeight: 500, fontFamily: 'var(--mono)' }}>{demoCosts.perHour.toFixed(4)} €</span>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--line)' }}>
          <span style={{ fontSize: 14 }}>Pro Tag (24 h, min/max gedeckelt)</span>
          <span style={{ fontWeight: 500 }}>{demoCosts.subtotal.toFixed(2)} €</span>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--line)' }}>
          <span style={{ fontSize: 14 }}>Rabatt ({discount}%)</span>
          <span style={{ color: 'var(--ok)', fontWeight: 500 }}>-{demoCosts.discount.toFixed(2)} €</span>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0' }}>
          <span style={{ fontSize: 14, fontWeight: 600 }}>Pro Tag netto</span>
          <span style={{ fontSize: 18, fontWeight: 700, color: 'var(--acc)' }}>{demoCosts.total.toFixed(2)} €</span>
        </div>
      </div>

      {/* Actions */}
      <div style={{ display: 'flex', gap: 8 }}>
        <button
          className="btn btn-primary"
          onClick={saveSettings}
          disabled={saving}
        >
          <Save size={16} /> {saving ? 'Speichern...' : 'Einstellungen speichern'}
        </button>
      </div>

      {/* Information */}
      <div style={{ marginTop: 24, padding: 16, background: 'rgba(var(--acc-r), .12)', borderRadius: 8, borderLeft: '4px solid var(--acc)' }}>
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
          <Info size={20} style={{ color: 'var(--acc)', flexShrink: 0 }} />
          <div>
            <h4 style={{ margin: '0 0 8px 0', fontSize: 14 }}>Wie funktioniert die Abrechnung?</h4>
            <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13, color: 'var(--txt)' }}>
              <li>Abgerechnet wird pro <strong>Stunde</strong>: GB-Stunden (RAM), Kern-Stunden (CPU) und Container-Stunden</li>
              <li>Grundlage ist der gemessene Verbrauch (Sampler alle 5 Minuten), aggregiert pro Tag</li>
              <li>Mindest- und Maximalpreis deckeln die Kosten <strong>pro Tag</strong></li>
              <li>Rabatt: Org-Rabatt (falls gesetzt) vor globalem Rabatt, dann USt auf den Netto-Betrag</li>
              <li>Org-spezifische Stundenpreise überschreiben die globalen Werte einzeln (Feld für Feld)</li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
