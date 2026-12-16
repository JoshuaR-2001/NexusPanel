/** Ticket-Detailansicht mit Admin-Panel und Chat. */

import { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
  ArrowLeft, CheckCircle, AlertCircle, Shield, Trash2,
  RefreshCw, FileText, Terminal, Info, Megaphone, Undo2,
} from 'lucide-react';
import { api } from '../../api/client';
import { getCurrentUserId } from '../../utils/auth';
import { useOrgPermissions } from '../../hooks/useOrgPermissions';
import type { Ticket, TicketStatus, TicketPriority, TicketKind } from '../../types';
import { TicketChat } from './TicketChat';
import { formatUserAgent, isUserAgentShortened } from './userAgent';
import './Tickets.css';

const STATUS_LABELS: Record<TicketStatus, string> = {
  open: 'Offen',
  in_progress: 'In Bearbeitung',
  resolved: 'Gelöst',
  closed: 'Geschlossen',
};

const PRIORITY_LABELS: Record<TicketPriority, string> = {
  low: 'Niedrig',
  medium: 'Mittel',
  high: 'Hoch',
  critical: 'Kritisch',
};

const KIND_LABELS: Record<TicketKind, string> = {
  bug: 'Fehler',
  feature_request: 'Feature-Request',
  question: 'Frage',
};

export default function TicketDetail() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);

  const [adminComment, setAdminComment] = useState('');
  const [newStatus, setNewStatus] = useState<TicketStatus | ''>('');
  const [newPriority, setNewPriority] = useState<TicketPriority | ''>('');

  const isSuperAdmin = (() => {
    // Rolle stammt aus dem nx_user-Cookie (K7) — reine UI-Info,
    // Backend prüft jede Anfrage ohnehin selbst.
    try {
      const raw = document.cookie
        .split(';')
        .map((c) => c.trim())
        .find((c) => c.startsWith('nx_user='));
      if (!raw) return false;
      const meta = JSON.parse(decodeURIComponent(raw.slice('nx_user='.length)));
      return meta?.role === 'super_admin';
    } catch { return false; }
  })();
  const currentUserId = getCurrentUserId();
  const isOwner = ticket !== null && ticket.user_id !== null && ticket.user_id === currentUserId;
  // Org-Rechte für Eskalation (ticket.manage = Owner/Admin der Ticket-Org)
  const { has: hasOrgPerm } = useOrgPermissions(ticket?.org_id);
  const canEscalate = !isSuperAdmin && ticket?.level === 'org' && !!ticket?.org_id && hasOrgPerm('ticket.manage');

  async function setLevel(level: 'org' | 'super_admin') {
    const msg = level === 'super_admin'
      ? 'Ticket an den Betreiber eskalieren? Es wird dann vom Panel-Betreiber statt von der Organisation bearbeitet.'
      : 'Ticket zurück an die Organisation geben?';
    if (!confirm(msg)) return;
    setUpdating(true);
    try {
      await api.patch(`/api/tickets/${id}/level`, { level });
      await fetchTicket();
    } catch {
      setError('Fehler beim Ändern der Zuständigkeit');
    } finally {
      setUpdating(false);
    }
  }

  async function setStatus(target: TicketStatus) {
    setUpdating(true);
    try {
      await api.patch(`/api/tickets/${id}/status`, { status: target });
      await fetchTicket();
    } catch {
      setError('Fehler beim Aktualisieren');
    } finally {
      setUpdating(false);
    }
  }

  useEffect(() => { fetchTicket(); }, [id]);

  async function fetchTicket() {
    try {
      setLoading(true);
      setError(null);
      const t = await api.get<Ticket>('/api/tickets/' + id);
      setTicket(t);
      setNewStatus(t.status);
      setNewPriority(t.priority);
    } catch {
      setError('Fehler beim Laden des Tickets');
    } finally {
      setLoading(false);
    }
  }

  async function updateStatus() {
    if (!isSuperAdmin) return;
    setUpdating(true);
    try {
      await api.patch(`/api/tickets/${id}/status`, {
        status: newStatus,
        admin_comment: adminComment || undefined,
        priority: newPriority || undefined,
      });
      await fetchTicket();
      setAdminComment('');
    } catch {
      setError('Fehler beim Aktualisieren');
    } finally {
      setUpdating(false);
    }
  }

  async function closeTicket() {
    if (!isSuperAdmin) return;
    if (!confirm('Ticket wirklich schließen?')) return;
    setUpdating(true);
    try {
      await api.patch(`/api/tickets/${id}/status`, {
        status: 'closed',
        admin_comment: adminComment || undefined,
      });
      await fetchTicket();
      setAdminComment('');
    } catch {
      setError('Fehler beim Schließen');
    } finally {
      setUpdating(false);
    }
  }

  async function deleteTicket() {
    if (!isSuperAdmin) return;
    if (!confirm('Ticket wirklich löschen? Diese Aktion kann nicht rückgängig gemacht werden!')) return;
    setUpdating(true);
    try {
      await api.delete(`/api/tickets/${id}`);
      navigate('/tickets');
    } catch {
      setError('Fehler beim Löschen');
      setUpdating(false);
    }
  }

  if (loading) {
    return (
      <div className="ticket-detail-page">
        <div className="tickets-loader"><RefreshCw size={20} /> Lade Ticket...</div>
      </div>
    );
  }

  if (error || !ticket) {
    return (
      <div className="ticket-detail-page">
        <div className="tickets-empty">
          <AlertCircle size={48} />
          <h3>{error || 'Ticket nicht gefunden'}</h3>
          <button className="btn btn-primary" onClick={() => navigate('/tickets')}>
            <ArrowLeft size={14} /> Zurück zur Übersicht
          </button>
        </div>
      </div>
    );
  }

  const fmt = (s: string) => new Date(s).toLocaleString('de-DE', {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });

  return (
    <div className="ticket-detail-page">
      {/* Header */}
      <div className="ticket-detail-header">
        <button className="back-link" onClick={() => navigate('/tickets')}>
          <ArrowLeft size={14} /> Zurück zur Übersicht
        </button>
        <div className="ticket-detail-title-row">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h1>{ticket.title}</h1>
            <div className="ticket-detail-badges">
              <span className="badge badge-lg" style={{ fontFamily: 'var(--mono)' }}>#{ticket.id}</span>
              <span className={`badge badge-lg badge-kind-${ticket.kind}`}>
                {KIND_LABELS[ticket.kind]}
              </span>
              <span className={`badge badge-lg badge-status-${ticket.status}`}>
                {STATUS_LABELS[ticket.status]}
              </span>
              <span className={`badge badge-lg badge-priority-${ticket.priority}`}>
                {PRIORITY_LABELS[ticket.priority]}
              </span>
              {ticket.level === 'super_admin' ? (
                <span className="badge badge-lg badge-level-super">
                  <Megaphone size={12} /> Betreiber
                </span>
              ) : (
                <span className="badge badge-lg badge-level-org">
                  Org-intern
                </span>
              )}
            </div>
          </div>
          <div className="ticket-meta-box">
            <dl>
              <dt>Erstellt</dt><dd>{fmt(ticket.created_at)}</dd>
              <dt>Aktualisiert</dt><dd>{fmt(ticket.updated_at)}</dd>
              {ticket.resolved_at && (<><dt>Gelöst</dt><dd>{fmt(ticket.resolved_at)}</dd></>)}
              <dt>User</dt><dd>{ticket.user_id ? `#${ticket.user_id}` : '—'}</dd>
            </dl>
          </div>
        </div>
      </div>

      {error && (
        <div className="alert alert-error"><AlertCircle size={16} /> {error}</div>
      )}

      <div className="ticket-grid">
        <div className="ticket-content">
          {/* Beschreibung */}
          <section className="ticket-section">
            <header className="ticket-section-header"><FileText size={16} /> Beschreibung</header>
            <div className="ticket-section-body"><p>{ticket.description}</p></div>
          </section>

          {/* Technische Details */}
          {(ticket.page_url || ticket.browser_info || ticket.correlation_id) && (
            <section className="ticket-section">
              <header className="ticket-section-header"><Info size={16} /> Technische Details</header>
              <table className="ticket-tech-table">
                <tbody>
                  {ticket.page_url && (
                    <tr><th>URL</th><td><code>{ticket.page_url}</code></td></tr>
                  )}
                  {ticket.browser_info && (
                    <tr>
                      <th>Browser</th>
                      <td>
                        {formatUserAgent(ticket.browser_info)}
                        {/* Der Rohwert bleibt erreichbar: fuer die Fehlersuche
                            zaehlt manchmal die exakte Build-Nummer oder das
                            Geraetemodell, das beim Eindampfen wegfaellt. */}
                        {isUserAgentShortened(ticket.browser_info) && (
                          <details className="ua-raw">
                            <summary>Vollständiger User-Agent</summary>
                            <code>{ticket.browser_info}</code>
                          </details>
                        )}
                      </td>
                    </tr>
                  )}
                  {ticket.correlation_id && (
                    <tr><th>Correlation ID</th><td><code>{ticket.correlation_id}</code></td></tr>
                  )}
                </tbody>
              </table>
            </section>
          )}

          {/* Logs */}
          {ticket.logs_json && (
            <section className="ticket-section">
              <header className="ticket-section-header"><Terminal size={16} /> Client-Logs</header>
              <pre className="ticket-logs">{ticket.logs_json}</pre>
            </section>
          )}

          {/* Legacy Admin-Kommentar */}
          {ticket.admin_comment && (
            <section className="ticket-section">
              <header className="ticket-section-header"><Shield size={16} /> Admin-Kommentar</header>
              <div className="ticket-section-body"><p>{ticket.admin_comment}</p></div>
            </section>
          )}

          {/* Chat */}
          <TicketChat
            ticketId={ticket.id}
            isSuperAdmin={isSuperAdmin}
            onNewComment={fetchTicket}
          />
        </div>

        {/* Owner-/Org-Admin-Aktionsleiste (für nicht-Super-Admins) */}
        {!isSuperAdmin && (isOwner || hasOrgPerm('ticket.manage')) && (
          <aside className="ticket-section admin-panel">
            <header className="ticket-section-header"><CheckCircle size={16} /> Aktionen</header>
            <div className="admin-actions" style={{ borderTop: 'none', paddingTop: 16 }}>
              {canEscalate && (
                <button
                  className="btn btn-secondary"
                  onClick={() => setLevel('super_admin')}
                  disabled={updating}
                  title="Das Ticket richtet sich nicht an die Organisation, sondern an den Panel-Betreiber"
                >
                  <Megaphone size={14} /> An Betreiber eskalieren
                </button>
              )}
              {ticket.status !== 'resolved' && ticket.status !== 'closed' && (
                <button
                  className="btn btn-primary"
                  onClick={() => setStatus('resolved')}
                  disabled={updating}
                >
                  <CheckCircle size={14} /> Als gelöst markieren
                </button>
              )}
              {(ticket.status === 'resolved' || ticket.status === 'closed') && (
                <button
                  className="btn btn-secondary"
                  onClick={() => setStatus('open')}
                  disabled={updating}
                >
                  <RefreshCw size={14} /> Wieder öffnen
                </button>
              )}
              {ticket.status !== 'closed' && (
                <button
                  className="btn btn-secondary"
                  onClick={() => {
                    if (confirm('Ticket wirklich schließen?')) setStatus('closed');
                  }}
                  disabled={updating}
                >
                  Ticket schließen
                </button>
              )}
              <p style={{ fontSize: 11, color: 'var(--txt-mut)', margin: '4px 2px 0', lineHeight: 1.4 }}>
                Status, Priorität und Kommentare durch Admins werden separat verwaltet.
              </p>
            </div>
          </aside>
        )}

        {/* Admin-Sidebar */}
        {isSuperAdmin && (
          <aside className="ticket-section admin-panel">
            <header className="ticket-section-header"><Shield size={16} /> Admin-Aktionen</header>

            <div className="form-group">
              <label>Status</label>
              <select value={newStatus} onChange={(e) => setNewStatus(e.target.value as TicketStatus)}>
                <option value="">Unverändert</option>
                <option value="open">Offen</option>
                <option value="in_progress">In Bearbeitung</option>
                <option value="resolved">Gelöst</option>
                <option value="closed">Geschlossen</option>
              </select>
            </div>

            <div className="form-group">
              <label>Priorität</label>
              <select value={newPriority} onChange={(e) => setNewPriority(e.target.value as TicketPriority)}>
                <option value="">Unverändert</option>
                <option value="low">Niedrig</option>
                <option value="medium">Mittel</option>
                <option value="high">Hoch</option>
                <option value="critical">Kritisch</option>
              </select>
            </div>

            <div className="form-group">
              <label>Kommentar</label>
              <textarea
                value={adminComment}
                onChange={(e) => setAdminComment(e.target.value)}
                rows={3}
                placeholder="Notiz oder Lösung..."
              />
            </div>

            <div className="admin-actions">
              <button
                className="btn btn-primary"
                onClick={updateStatus}
                disabled={updating || (!newStatus && !adminComment && !newPriority)}
              >
                {updating ? <RefreshCw size={14} className="spin" /> : <CheckCircle size={14} />}
                {updating ? 'Aktualisiere...' : 'Aktualisieren'}
              </button>
              {ticket.org_id && ticket.level === 'super_admin' && (
                <button
                  className="btn btn-secondary"
                  onClick={() => setLevel('org')}
                  disabled={updating}
                  title="Ticket zurück an die Organisation geben"
                >
                  <Undo2 size={14} /> Zurück an Org
                </button>
              )}
              {ticket.org_id && ticket.level === 'org' && (
                <button
                  className="btn btn-secondary"
                  onClick={() => setLevel('super_admin')}
                  disabled={updating}
                >
                  <Megaphone size={14} /> Als Betreiber-Ticket markieren
                </button>
              )}
              {ticket.status !== 'closed' && (
                <button className="btn btn-secondary" onClick={closeTicket} disabled={updating}>
                  <CheckCircle size={14} /> Ticket schließen
                </button>
              )}
              <button className="btn btn-danger" onClick={deleteTicket} disabled={updating}>
                <Trash2 size={14} /> Ticket löschen
              </button>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
