/** Neues Ticket erstellen (Fehlerbericht oder Support-Anfrage). */

import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, AlertCircle, Send, Building2 } from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { TicketKind, TicketPriority } from '../../types';
import { TEXT_MAX_BYTES, textLimitState } from './textLimit';
import './Tickets.css';

const PRIORITIES: { value: TicketPriority; label: string }[] = [
  { value: 'low', label: 'Niedrig' },
  { value: 'medium', label: 'Mittel' },
  { value: 'high', label: 'Hoch' },
  { value: 'critical', label: 'Kritisch' },
];

const KINDS: { value: TicketKind; label: string; hint: string }[] = [
  { value: 'bug', label: 'Fehler', hint: 'Etwas funktioniert nicht wie erwartet' },
  { value: 'feature_request', label: 'Feature-Request', hint: 'Wunsch fuer neue Funktion' },
  { value: 'question', label: 'Frage', hint: 'Hilfe oder Erklaerung benoetigt' },
];

export default function CreateTicket() {
  const navigate = useNavigate();
  const { currentOrg } = useOrg();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [formData, setFormData] = useState({
    title: '',
    description: '',
    page_url: '',
    browser_info: '',
    correlation_id: '',
    priority: 'medium' as TicketPriority,
    kind: 'bug' as TicketKind,
  });

  // Erscheint erst kurz vor der Byte-Grenze der TEXT-Spalte, siehe textLimit.ts.
  const descLimit = textLimitState(formData.description);

  function handleChange(
    e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>
  ) {
    const { name, value } = e.target;
    setFormData((prev) => ({ ...prev, [name]: value }));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      const payload = {
        title: formData.title,
        description: formData.description,
        // Tickets sind org-gebunden: aktuelles Org-Kontext mitsenden.
        // Ohne Org geht das Ticket direkt an den Betreiber.
        org_id: currentOrg?.id ?? null,
        page_url: formData.page_url || null,
        browser_info: formData.browser_info || navigator.userAgent,
        correlation_id: formData.correlation_id.trim() ? formData.correlation_id.trim() : null,
        priority: formData.priority,
        kind: formData.kind,
      };

      await api.post('/api/tickets', payload);
      navigate('/tickets');
    } catch {
      setError('Fehler beim Erstellen des Tickets');
      setLoading(false);
    }
  }

  return (
    <div className="ticket-create-page">
      <div className="tickets-header">
        <div>
          <button className="back-link" onClick={() => navigate('/tickets')}
            style={{ background: 'none', border: 'none', color: 'var(--txt-mut)', display: 'inline-flex', alignItems: 'center', gap: 6, marginBottom: 8, cursor: 'pointer', padding: 0 }}>
            <ArrowLeft size={14} /> Zurück zur Übersicht
          </button>
          <h1>Neues Ticket</h1>
          <p>
            <Building2 size={13} style={{ verticalAlign: 'middle', marginRight: 4 }} />
            {currentOrg
              ? `Wird für „${currentOrg.name}" erstellt — Org-Admins können es bei Bedarf an den Betreiber eskalieren.`
              : 'Keine Organisation aktiv — das Ticket geht direkt an den Betreiber.'}
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} /> {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="ticket-section">
        <div className="create-form">
          <div className="form-row">
            <label>Typ</label>
            <div className="priority-pills">
              {KINDS.map((k) => (
                <button
                  key={k.value} type="button"
                  className={formData.kind === k.value ? `active badge-kind-${k.value}` : ''}
                  title={k.hint}
                  onClick={() => setFormData((s) => ({ ...s, kind: k.value }))}
                >
                  {k.label}
                </button>
              ))}
            </div>
          </div>

          <div className="form-row">
            <label htmlFor="title">Titel <span className="req">*</span></label>
            <input
              type="text" id="title" name="title" required
              value={formData.title} onChange={handleChange}
              placeholder="Kurze Zusammenfassung des Problems"
            />
          </div>

          <div className="form-row">
            <label htmlFor="description">Beschreibung <span className="req">*</span></label>
            <textarea
              id="description" name="description" required rows={6}
              value={formData.description} onChange={handleChange}
              placeholder="Was ist passiert? Was hast du erwartet? Schritte zum Reproduzieren..."
            />
            {descLimit.show && (
              <div className={`text-limit${descLimit.over ? ' over' : ''}`}>
                {descLimit.used.toLocaleString('de-DE')} / {TEXT_MAX_BYTES.toLocaleString('de-DE')} Bytes
                {descLimit.over && ' — bitte kürzen, sonst lässt sich das Ticket nicht absenden'}
              </div>
            )}
          </div>

          <div className="form-row">
            <label>Priorität</label>
            <div className="priority-pills">
              {PRIORITIES.map((p) => (
                <button
                  key={p.value} type="button"
                  className={formData.priority === p.value ? `active badge-priority-${p.value}` : ''}
                  onClick={() => setFormData((s) => ({ ...s, priority: p.value }))}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div className="form-row">
            <label htmlFor="page_url">URL <small style={{ color: 'var(--txt-mut)', fontWeight: 400 }}>(optional)</small></label>
            <input
              type="url" id="page_url" name="page_url"
              value={formData.page_url} onChange={handleChange}
              placeholder="https://..."
            />
          </div>

          <div className="form-row">
            <label htmlFor="browser_info">Browser-Info <small style={{ color: 'var(--txt-mut)', fontWeight: 400 }}>(optional)</small></label>
            <input
              type="text" id="browser_info" name="browser_info"
              value={formData.browser_info} onChange={handleChange}
              placeholder="Chrome 120, Firefox 121, ..."
            />
          </div>

          <div className="form-row">
            <label htmlFor="correlation_id">Correlation ID <small style={{ color: 'var(--txt-mut)', fontWeight: 400 }}>(optional, z. B. aus Error-Logs)</small></label>
            <input
              type="text" id="correlation_id" name="correlation_id"
              value={formData.correlation_id} onChange={handleChange}
              placeholder="z. B. abc123-xyz"
            />
          </div>
        </div>

        <div className="create-actions">
          <button type="submit" className="btn btn-primary" disabled={loading || descLimit.over}>
            <Send size={15} />
            {loading ? 'Wird erstellt...' : 'Ticket erstellen'}
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => navigate('/tickets')}>
            Abbrechen
          </button>
        </div>
      </form>
    </div>
  );
}
