/** Admin-Tickets-Übersicht für Super-Admins. */

import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Trash2, Eye, MessageSquare, Filter, RefreshCw,
  Ticket as TicketIcon, AlertCircle, CheckCircle, Clock, Megaphone,
} from 'lucide-react';
import { api, showToast } from '../../api/client';
import type { TicketListItem, TicketStatus, TicketPriority, TicketLevel } from '../../types';

const statusLabels: Record<TicketStatus, string> = {
  open: 'Offen',
  in_progress: 'In Bearbeitung',
  resolved: 'Gelöst',
  closed: 'Geschlossen',
};

const priorityLabels: Record<TicketPriority, string> = {
  low: 'Niedrig',
  medium: 'Mittel',
  high: 'Hoch',
  critical: 'Kritisch',
};

// Farbpaare über CSS-Variablen — passen sich Theme an.
const statusBadgeStyle: Record<TicketStatus, React.CSSProperties> = {
  open:        { color: 'var(--acc)',         borderColor: 'rgba(var(--acc-r), .35)', background: 'var(--surface)' },
  in_progress: { color: 'var(--info, var(--acc))', borderColor: 'var(--line)', background: 'var(--surface)' },
  resolved:    { color: 'var(--ok)', borderColor: 'var(--line)', background: 'var(--surface)' },
  closed:      { color: 'var(--txt-mut)',     borderColor: 'var(--line)', background: 'var(--surface)' },
};

const priorityBadgeStyle: Record<TicketPriority, React.CSSProperties> = {
  low:      { color: 'var(--txt-mut)',     borderColor: 'var(--line)', background: 'var(--surface)' },
  medium:   { color: 'var(--acc)',         borderColor: 'rgba(var(--acc-r), .35)', background: 'var(--surface)' },
  high:     { color: 'var(--info, var(--acc))', borderColor: 'var(--line)', background: 'var(--surface)' },
  critical: { color: 'var(--err)',   borderColor: 'var(--line)', background: 'var(--surface)' },
};

const statusIcons: Record<TicketStatus, React.JSX.Element> = {
  open: <Clock size={12} />,
  in_progress: <AlertCircle size={12} />,
  resolved: <CheckCircle size={12} />,
  closed: <TicketIcon size={12} />,
};

const badgeBase: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '3px 10px',
  borderRadius: 999,
  fontSize: 12,
  fontWeight: 500,
  border: '1px solid',
  whiteSpace: 'nowrap',
};

export default function AdminTickets() {
  const navigate = useNavigate();
  const [tickets, setTickets] = useState<TicketListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [filterStatus, setFilterStatus] = useState<TicketStatus | 'all'>('all');
  const [filterPriority, setFilterPriority] = useState<TicketPriority | 'all'>('all');
  const [filterLevel, setFilterLevel] = useState<TicketLevel | 'all'>('super_admin');
  const [deleting, setDeleting] = useState<number | null>(null);

  useEffect(() => {
    loadTickets();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterStatus, filterPriority, filterLevel]);

  async function loadTickets() {
    try {
      setLoading(true);
      const params = new URLSearchParams();
      if (filterStatus !== 'all') params.set('status', filterStatus);
      if (filterPriority !== 'all') params.set('priority', filterPriority);
      if (filterLevel !== 'all') params.set('level', filterLevel);
      params.set('limit', '100');

      const data = await api.get<{ tickets: TicketListItem[] }>(`/api/tickets?${params.toString()}`);
      setTickets(data.tickets || []);
    } catch {
      showToast('Fehler beim Laden', 'error');
    } finally {
      setLoading(false);
    }
  }

  async function deleteTicket(ticketId: number) {
    if (!confirm('Ticket wirklich löschen? Diese Aktion kann nicht rückgängig gemacht werden!')) return;
    setDeleting(ticketId);
    try {
      await api.delete(`/api/tickets/${ticketId}`);
      setTickets(tickets.filter((t) => t.id !== ticketId));
      showToast('Ticket gelöscht', 'success');
    } catch {
      showToast('Fehler beim Löschen', 'error');
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="section">
      {/* Kopfzeile */}
      <div
        className="section-header"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}
      >
        <div>
          <h2 style={{ fontSize: 15, margin: 0, display: 'flex', alignItems: 'center', gap: 8 }}>
            <TicketIcon size={18} />
            Ticket-Übersicht
          </h2>
          <p style={{ fontSize: 12, color: 'var(--txt-mut)', margin: '4px 0 0' }}>
            {tickets.length} {tickets.length === 1 ? 'Ticket' : 'Tickets'} gefunden
          </p>
        </div>
        <button
          className="btn btn-secondary btn-sm"
          onClick={loadTickets}
          disabled={loading}
        >
          <RefreshCw size={14} style={loading ? { animation: 'spin 1s linear infinite' } : undefined} />
          Aktualisieren
        </button>
      </div>

      {/* Filter */}
      <div
        style={{
          display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap',
          padding: '12px 0', marginBottom: 8,
        }}
      >
        <Filter size={16} style={{ color: 'var(--txt-mut)' }} />
        <span style={{ fontSize: 13, color: 'var(--txt)', fontWeight: 500 }}>Filter:</span>

        <select
          value={filterStatus}
          onChange={(e) => setFilterStatus(e.target.value as TicketStatus | 'all')}
          style={{ padding: '6px 10px', fontSize: 13, width: 'auto' }}
        >
          <option value="all">Alle Status</option>
          <option value="open">Offen</option>
          <option value="in_progress">In Bearbeitung</option>
          <option value="resolved">Gelöst</option>
          <option value="closed">Geschlossen</option>
        </select>

        <select
          value={filterLevel}
          onChange={(e) => setFilterLevel(e.target.value as TicketLevel | 'all')}
          style={{ padding: '6px 10px', fontSize: 13, width: 'auto' }}
        >
          <option value="super_admin">Betreiber-Tickets</option>
          <option value="org">Org-interne Tickets</option>
          <option value="all">Alle Ebenen</option>
        </select>

        <select
          value={filterPriority}
          onChange={(e) => setFilterPriority(e.target.value as TicketPriority | 'all')}
          style={{ padding: '6px 10px', fontSize: 13, width: 'auto' }}
        >
          <option value="all">Alle Prioritäten</option>
          <option value="low">Niedrig</option>
          <option value="medium">Mittel</option>
          <option value="high">Hoch</option>
          <option value="critical">Kritisch</option>
        </select>
      </div>

      {/* Tabelle */}
      {loading ? (
        <div className="empty-state" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 10 }}>
          <RefreshCw size={18} style={{ animation: 'spin 1s linear infinite' }} />
          <span>Lade Tickets...</span>
        </div>
      ) : tickets.length === 0 ? (
        <div className="empty-state" style={{ textAlign: 'center', padding: '40px 16px' }}>
          <TicketIcon size={42} style={{ color: 'var(--txt-mut)', margin: '0 auto 12px', display: 'block' }} />
          <p style={{ color: 'var(--txt)', fontSize: 15, fontWeight: 500, margin: 0 }}>Keine Tickets gefunden</p>
          <p style={{ color: 'var(--txt-mut)', fontSize: 13, marginTop: 6 }}>
            Passen Sie die Filter an oder erstellen Sie ein neues Ticket
          </p>
        </div>
      ) : (
        <table className="data-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>Titel</th>
              <th>User</th>
              <th>Org</th>
              <th>Status</th>
              <th>Priorität</th>
              <th>Erstellt</th>
              <th>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {tickets.map((ticket) => (
              <tr key={ticket.id}>
                <td style={{ fontFamily: 'var(--mono)', color: 'var(--txt-mut)' }}>
                  #{ticket.id}
                  {ticket.level === 'super_admin' && filterLevel !== 'super_admin' && (
                    <Megaphone size={12} style={{ marginLeft: 6, color: 'var(--acc)', verticalAlign: 'middle' }} />
                  )}
                </td>
                <td>
                  <div
                    style={{
                      fontWeight: 500, color: 'var(--txt)',
                      maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                    }}
                    title={ticket.title}
                  >
                    {ticket.title}
                  </div>
                </td>
                <td style={{ color: 'var(--txt-mut)' }}>#{ticket.user_id || '-'}</td>
                <td style={{ color: 'var(--txt-mut)' }}>#{ticket.org_id || '-'}</td>
                <td>
                  <span style={{ ...badgeBase, ...statusBadgeStyle[ticket.status] }}>
                    {statusIcons[ticket.status]}
                    {statusLabels[ticket.status]}
                  </span>
                </td>
                <td>
                  <span style={{ ...badgeBase, ...priorityBadgeStyle[ticket.priority] }}>
                    {priorityLabels[ticket.priority]}
                  </span>
                </td>
                <td style={{ color: 'var(--txt-mut)', fontSize: 13 }}>
                  {new Date(ticket.created_at).toLocaleDateString('de-DE', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                  })}
                </td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button
                      className="icon-btn"
                      title="Ansehen"
                      onClick={() => navigate(`/tickets/${ticket.id}`)}
                      disabled={deleting === ticket.id}
                    >
                      <Eye size={14} />
                    </button>
                    <button
                      className="icon-btn"
                      title="Kommentare"
                      onClick={() => navigate(`/tickets/${ticket.id}`)}
                      disabled={deleting === ticket.id}
                    >
                      <MessageSquare size={14} />
                    </button>
                    <button
                      className="icon-btn"
                      title="Löschen"
                      onClick={() => deleteTicket(ticket.id)}
                      disabled={deleting === ticket.id}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
