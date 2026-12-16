/** Ticket-Übersicht mit Kanban (Default, Drag&Drop) und Tabelle. */

import { useState, useEffect, useMemo, type CSSProperties } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Plus, Search, Ticket as TicketIcon, Clock, AlertCircle, CheckCircle,
  AlertTriangle, LayoutGrid, Table as TableIcon, RefreshCw, Megaphone,
} from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import { useOrgPermissions } from '../../hooks/useOrgPermissions';
import type { TicketListItem, TicketStatus, TicketPriority, TicketKind } from '../../types';
import './Tickets.css';

type ViewMode = 'kanban' | 'table';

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
  feature_request: 'Feature',
  question: 'Frage',
};

const KANBAN_COLUMNS: TicketStatus[] = ['open', 'in_progress', 'resolved', 'closed'];

export default function Tickets() {
  const navigate = useNavigate();
  const { currentOrg } = useOrg();
  const { has } = useOrgPermissions(currentOrg?.id);
  const [tickets, setTickets] = useState<TicketListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>(() => (localStorage.getItem('tickets-view') as ViewMode) || 'kanban');
  const [search, setSearch] = useState('');
  const [filterPriority, setFilterPriority] = useState<TicketPriority | 'all'>('all');
  const [filterKind, setFilterKind] = useState<TicketKind | 'all'>('all');
  const [statusFilter, setStatusFilter] = useState<TicketStatus | 'all'>('all');
  const [dragOverCol, setDragOverCol] = useState<TicketStatus | null>(null);

  const isSuperAdmin = useMemo(() => {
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
  }, []);

  useEffect(() => { fetchTickets(); }, [currentOrg?.id]);

  useEffect(() => { localStorage.setItem('tickets-view', view); }, [view]);

  async function fetchTickets() {
    try {
      setLoading(true);
      setError(null);
      // Tickets sind org-gebunden: Liste auf die aktuelle Org einschränken.
      // Ohne Org (z. B. User ohne Mitgliedschaft) → eigene Tickets.
      const query = currentOrg ? `?org_id=${currentOrg.id}` : '';
      const response = await api.get<{ tickets: TicketListItem[]; total: number; limit: number; offset: number }>(`/api/tickets${query}`);
      setTickets(response.tickets);
    } catch {
      setError('Fehler beim Laden der Tickets');
    } finally {
      setLoading(false);
    }
  }

  // Status per Drag&Drop dürfen Super-Admins und Org-Ticket-Manager ändern
  const canManage = isSuperAdmin || has('ticket.manage');

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tickets.filter((t) => {
      if (filterPriority !== 'all' && t.priority !== filterPriority) return false;
      if (filterKind !== 'all' && t.kind !== filterKind) return false;
      if (statusFilter !== 'all' && t.status !== statusFilter) return false;
      if (q && !(t.title.toLowerCase().includes(q) || t.description.toLowerCase().includes(q))) return false;
      return true;
    });
  }, [tickets, search, filterPriority, filterKind, statusFilter]);

  const stats = useMemo(() => ({
    open: tickets.filter((t) => t.status === 'open').length,
    in_progress: tickets.filter((t) => t.status === 'in_progress').length,
    resolved: tickets.filter((t) => t.status === 'resolved').length,
    critical: tickets.filter((t) => t.priority === 'critical' && t.status !== 'closed').length,
  }), [tickets]);

  function fmtDate(s: string) {
    return new Date(s).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: '2-digit' });
  }

  // === Drag & Drop ===
  async function handleDrop(targetStatus: TicketStatus, ticketId: number) {
    setDragOverCol(null);
    const ticket = tickets.find((t) => t.id === ticketId);
    if (!ticket || ticket.status === targetStatus) return;
    if (!canManage) return;

    const previous = tickets;
    setTickets((prev) => prev.map((t) => (t.id === ticketId ? { ...t, status: targetStatus } : t)));
    try {
      await api.patch(`/api/tickets/${ticketId}/status`, { status: targetStatus });
    } catch {
      setTickets(previous);
      setError('Status konnte nicht geändert werden');
    }
  }

  function onDragStart(e: React.DragEvent, id: number) {
    e.dataTransfer.setData('text/plain', String(id));
    e.dataTransfer.effectAllowed = 'move';
    (e.currentTarget as HTMLElement).classList.add('dragging');
  }
  function onDragEnd(e: React.DragEvent) {
    (e.currentTarget as HTMLElement).classList.remove('dragging');
  }

  return (
    <div className="tickets-page">
      {/* Header */}
      <div className="tickets-header">
        <div>
          <h1><TicketIcon size={26} />{currentOrg ? `Tickets — ${currentOrg.name}` : 'Meine Tickets'}</h1>
          <p>{loading ? 'Laden...' : `${filtered.length} von ${tickets.length} ${tickets.length === 1 ? 'Ticket' : 'Tickets'}`}</p>
        </div>
        <button className="btn btn-primary" onClick={() => navigate('/tickets/new')}>
          <Plus size={16} /> Neues Ticket
        </button>
      </div>

      {/* Stats */}
      <div className="tickets-stats">
        <StatCard
          icon={<Clock size={20} />} color="var(--info)"
          label="Offen" value={stats.open}
          active={statusFilter === 'open'}
          onClick={() => setStatusFilter(statusFilter === 'open' ? 'all' : 'open')}
        />
        <StatCard
          icon={<AlertCircle size={20} />} color="var(--warn)"
          label="In Bearbeitung" value={stats.in_progress}
          active={statusFilter === 'in_progress'}
          onClick={() => setStatusFilter(statusFilter === 'in_progress' ? 'all' : 'in_progress')}
        />
        <StatCard
          icon={<CheckCircle size={20} />} color="var(--ok)"
          label="Gelöst" value={stats.resolved}
          active={statusFilter === 'resolved'}
          onClick={() => setStatusFilter(statusFilter === 'resolved' ? 'all' : 'resolved')}
        />
        <StatCard
          icon={<AlertTriangle size={20} />} color="var(--err)"
          label="Kritisch offen" value={stats.critical}
          active={filterPriority === 'critical'}
          onClick={() => setFilterPriority(filterPriority === 'critical' ? 'all' : 'critical')}
        />
      </div>

      {/* Toolbar */}
      <div className="tickets-toolbar">
        <div className="tickets-search">
          <Search size={15} />
          <input
            type="text"
            placeholder="Tickets durchsuchen..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <div className="pill-group">
          {(['all', 'low', 'medium', 'high', 'critical'] as const).map((p) => (
            <button
              key={p}
              className={filterPriority === p ? 'active' : ''}
              onClick={() => setFilterPriority(p)}
            >
              {p === 'all' ? 'Alle' : PRIORITY_LABELS[p]}
            </button>
          ))}
        </div>
        <div className="pill-group">
          {(['all', 'bug', 'feature_request', 'question'] as const).map((k) => (
            <button
              key={k}
              className={filterKind === k ? 'active' : ''}
              onClick={() => setFilterKind(k)}
            >
              {k === 'all' ? 'Alle Typen' : KIND_LABELS[k]}
            </button>
          ))}
        </div>
        <div className="toolbar-spacer" />
        <button className="icon-btn" onClick={fetchTickets} title="Aktualisieren">
          <RefreshCw size={15} />
        </button>
        <div className="view-toggle">
          <button
            className={view === 'kanban' ? 'active' : ''}
            onClick={() => setView('kanban')}
            title="Kanban"
          ><LayoutGrid size={16} /></button>
          <button
            className={view === 'table' ? 'active' : ''}
            onClick={() => setView('table')}
            title="Tabelle"
          ><TableIcon size={16} /></button>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} /> {error}
        </div>
      )}

      {loading ? (
        <div className="tickets-loader"><RefreshCw size={20} /> Lade Tickets...</div>
      ) : tickets.length === 0 ? (
        <div className="tickets-empty">
          <TicketIcon size={56} />
          <h3>Keine Tickets vorhanden</h3>
          <p>Erstelle dein erstes Ticket, um Probleme oder Anfragen zu erfassen.</p>
          <button className="btn btn-primary" onClick={() => navigate('/tickets/new')}>
            <Plus size={16} /> Neues Ticket
          </button>
        </div>
      ) : filtered.length === 0 ? (
        <div className="tickets-empty">
          <Search size={56} />
          <h3>Keine Treffer</h3>
          <p>Passe Suche oder Filter an, um Tickets zu sehen.</p>
        </div>
      ) : view === 'kanban' ? (
        <div className="kanban">
          {KANBAN_COLUMNS.map((status) => {
            const items = filtered.filter((t) => t.status === status);
            return (
              <div
                key={status}
                className={`kanban-col${dragOverCol === status ? ' drag-over' : ''}`}
                onDragOver={(e) => {
                  if (!canManage) return;
                  e.preventDefault();
                  e.dataTransfer.dropEffect = 'move';
                  if (dragOverCol !== status) setDragOverCol(status);
                }}
                onDragLeave={(e) => {
                  if ((e.currentTarget as HTMLElement).contains(e.relatedTarget as Node)) return;
                  setDragOverCol((c) => (c === status ? null : c));
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  const id = Number(e.dataTransfer.getData('text/plain'));
                  if (id) handleDrop(status, id);
                }}
              >
                <div className="kanban-col-header">
                  <span className={`kanban-col-dot ${status}`} />
                  {STATUS_LABELS[status]}
                  <span className="kanban-col-count">{items.length}</span>
                </div>
                <div className="kanban-col-body">
                  {items.length === 0 ? (
                    <div className="kanban-empty">
                      {canManage ? 'Hier her ziehen' : 'Keine Tickets'}
                    </div>
                  ) : items.map((t) => (
                    <div
                      key={t.id}
                      className="kanban-card"
                      draggable={canManage}
                      onDragStart={(e) => onDragStart(e, t.id)}
                      onDragEnd={onDragEnd}
                      onClick={() => navigate(`/tickets/${t.id}`)}
                    >
                      <div className="kanban-card-title">{t.title}</div>
                      <div className="kanban-card-meta">
                        <span className="id">#{t.id}</span>
                        <span className={`badge badge-kind-${t.kind}`}>
                          {KIND_LABELS[t.kind]}
                        </span>
                        <span className={`badge badge-priority-${t.priority}`}>
                          {PRIORITY_LABELS[t.priority]}
                        </span>
                        {t.level === 'super_admin' && (
                          <span className="badge badge-level-super">
                            <Megaphone size={10} /> Betreiber
                          </span>
                        )}
                      </div>
                      <div className="kanban-card-meta">
                        <span><Clock size={11} style={{ verticalAlign: 'middle', marginRight: 4 }} />{fmtDate(t.created_at)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="tickets-table-wrap">
          <table className="tickets-table">
            <thead>
              <tr>
                <th className="col-id">ID</th>
                <th>Titel</th>
                <th>Typ</th>
                <th>Status</th>
                <th>Priorität</th>
                <th className="col-date col-creator">Ersteller</th>
                <th className="col-date">Erstellt</th>
                <th className="col-date">Aktualisiert</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((t) => (
                <tr key={t.id} onClick={() => navigate(`/tickets/${t.id}`)}>
                  <td className="col-id">#{t.id}</td>
                  <td className="col-title">
                    {t.title}
                    <small>{t.description}</small>
                  </td>
                  <td><span className={`badge badge-kind-${t.kind}`}>{KIND_LABELS[t.kind]}</span></td>
                  <td>
                    <span className={`badge badge-status-${t.status}`}>{STATUS_LABELS[t.status]}</span>
                    {t.level === 'super_admin' && (
                      <span className="badge badge-level-super" style={{ marginLeft: 6 }}>
                        <Megaphone size={10} /> Betreiber
                      </span>
                    )}
                  </td>
                  <td><span className={`badge badge-priority-${t.priority}`}>{PRIORITY_LABELS[t.priority]}</span></td>
                  <td className="col-date col-creator">{t.user_id ? `User #${t.user_id}` : '—'}</td>
                  <td className="col-date">{fmtDate(t.created_at)}</td>
                  <td className="col-date">{fmtDate(t.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

interface StatCardProps {
  icon: React.ReactNode;
  color: string;
  label: string;
  value: number;
  active: boolean;
  onClick: () => void;
}

function StatCard({ icon, color, label, value, active, onClick }: StatCardProps) {
  return (
    <div
      className={`tickets-stat${active ? ' active' : ''}`}
      onClick={onClick}
      style={{ '--acc': color } as CSSProperties}
    >
      <div className="tickets-stat-icon" style={{ background: color, boxShadow: `0 4px 12px ${color}40` }}>
        {icon}
      </div>
      <div className="tickets-stat-info">
        <span className="tickets-stat-value">{value}</span>
        <span className="tickets-stat-label">{label}</span>
      </div>
    </div>
  );
}
