import { useEffect, useState } from 'react';
import { History, Play, Square, RotateCw, Plus, Trash2, Pencil, ChevronRight } from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import './Activity.css';

interface ActivityEntry {
  id: number;
  user_id: number;
  username: string;
  org_id: number | null;
  action: string;
  target_type: string | null;
  target_id: number | null;
  target_name: string | null;
  details: Record<string, unknown> | null;
  ip_address: string | null;
  created_at: string;
}

interface ActivityResponse {
  items: ActivityEntry[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

const actionIcons: Record<string, typeof Play> = {
  'server.start': Play,
  'server.stop': Square,
  'server.restart': RotateCw,
  'server.create': Plus,
  'server.delete': Trash2,
  'palworld.settings_save': History,
  'files.write': History,
  'files.upload': History,
  'files.mkdir': Plus,
  'files.delete': Trash2,
  'files.rename': Pencil,
  'backup.create': History,
  'backup.restore': RotateCw,
  'backup.delete': Trash2,
  'schedule.create': Plus,
  'schedule.update': Pencil,
  'schedule.delete': Trash2,
  'org.discord.member_add': Plus,
  'org.discord.member_update': Pencil,
  'org.discord.member_remove': Trash2,
};

const actionLabels: Record<string, string> = {
  'server.start': 'Server gestartet',
  'server.stop': 'Server gestoppt',
  'server.restart': 'Server neugestartet',
  'server.create': 'Server erstellt',
  'server.delete': 'Server gelöscht',
  'server.update': 'Server aktualisiert',
  'server.recreate': 'Server neu aufgesetzt',
  'server.transfer': 'Server transferiert',
  'user.login': 'Angemeldet',
  'org.update': 'Organisation bearbeitet',
  'org.create': 'Organisation erstellt',
  'org.delete': 'Organisation gelöscht',
  'member.add': 'Mitglied hinzugefügt',
  'member.remove': 'Mitglied entfernt',
  'member.update': 'Mitgliedschaft aktualisiert',
  // Vom Discord-Rollen-Sync ausgelöst, ohne menschliches Zutun — deshalb im
  // Text ausdrücklich benannt.
  'org.discord.member_add': 'Mitglied über Discord-Rolle aufgenommen',
  'org.discord.member_update': 'Rolle über Discord-Rolle geändert',
  'org.discord.member_remove': 'Mitgliedschaft über Discord-Rolle entzogen',
  'billing.update': 'Billing-Einstellungen geändert',
  'palworld.settings_save': 'PalWorld Einstellungen gespeichert',
  'files.write': 'Datei bearbeitet',
  'files.upload': 'Datei hochgeladen',
  'files.mkdir': 'Verzeichnis erstellt',
  'files.delete': 'Datei gelöscht',
  'files.rename': 'Datei umbenannt',
  'backup.create': 'Backup erstellt',
  'backup.restore': 'Backup wiederhergestellt',
  'backup.delete': 'Backup gelöscht',
  'schedule.create': 'Zeitplan erstellt',
  'schedule.update': 'Zeitplan aktualisiert',
  'schedule.delete': 'Zeitplan gelöscht',
};

// Hübsche Labels für Detail-Felder
const fieldLabels: Record<string, string> = {
  name: 'Name',
  template_name: 'Template',
  cpu_limit: 'CPU-Kerne',
  ram_limit_mb: 'RAM (MB)',
  domain: 'Domain',
  ports: 'Ports',
  status: 'Status',
  game_config: 'Spiel-Konfig',
  path: 'Pfad',
  filename: 'Dateiname',
  size_before: 'Größe vorher (Bytes)',
  size_after: 'Größe nachher (Bytes)',
  lines_before: 'Zeilen vorher',
  lines_after: 'Zeilen nachher',
  lines_added: 'Zeilen hinzugefügt',
  lines_removed: 'Zeilen entfernt',
  type: 'Typ',
  created: 'Neu erstellt',
  overwritten: 'Überschrieben',
  is_text: 'Textdatei',
  diff_truncated: 'Diff gekürzt',
  from: 'Von',
  to: 'Nach',
  role: 'Rolle',
  previous_role: 'Vorherige Rolle',
  source: 'Ausgelöst durch',
};

function formatValue(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? 'Ja' : 'Nein';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

export default function Activity() {
  const { currentOrg } = useOrg();
  const [logs, setLogs] = useState<ActivityEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  useEffect(() => {
    const params = currentOrg
      ? `?org_id=${currentOrg.id}&page=1&page_size=100`
      : '?page=1&page_size=100';
    api.get<ActivityResponse>(`/api/activity${params}`)
      .then((data) => {
        setLogs(data.items || []);
        setLoading(false);
      })
      .catch(() => {
        setLogs([]);
        setLoading(false);
      });
  }, [currentOrg?.id]);

  function toggle(id: number) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function formatSummary(action: string, details: Record<string, unknown> | null): string {
    if (!details) return '';
    if (action === 'server.create') {
      const cpu = details.cpu_limit;
      const ram = details.ram_limit_mb;
      if (cpu !== undefined && ram !== undefined) {
        return `(${cpu} CPU, ${ram} MB RAM)`;
      }
    }
    if (action === 'server.update') {
      const keys = Object.keys(details);
      if (keys.length === 0) return '';
      return `(${keys.length === 1 ? keys[0] : `${keys.length} Felder`} geändert)`;
    }
    if (action === 'files.write' || action === 'files.upload') {
      const added = details.lines_added;
      const removed = details.lines_removed;
      if (typeof added === 'number' || typeof removed === 'number') {
        return `(+${added ?? 0} / -${removed ?? 0})`;
      }
      if (typeof details.size_after === 'number') {
        return `(${details.size_after} B)`;
      }
    }
    return '';
  }

  function formatTime(iso: string) {
    const d = new Date(iso);
    const now = new Date();
    const diff = now.getTime() - d.getTime();
    if (diff < 60000) return 'Gerade eben';
    if (diff < 3600000) return `vor ${Math.floor(diff / 60000)} Min.`;
    if (diff < 86400000) return `vor ${Math.floor(diff / 3600000)} Std.`;
    return d.toLocaleDateString('de-DE') + ' ' + d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  }

  function exactTime(iso: string) {
    return new Date(iso).toLocaleString('de-DE');
  }

  function renderDetails(entry: ActivityEntry) {
    const d = entry.details ?? {};
    const diff = typeof d.diff === 'string' ? d.diff : null;
    const fieldEntries: Array<[string, unknown]> = Object.entries(d).filter(
      ([k]) => k !== 'diff'
    );

    return (
      <div className="activity-expanded">
        <div className="activity-meta">
          <div><span className="meta-key">Zeit:</span> <span>{exactTime(entry.created_at)}</span></div>
          {entry.ip_address && (
            <div><span className="meta-key">IP:</span> <span>{entry.ip_address}</span></div>
          )}
          {entry.target_type && (
            <div>
              <span className="meta-key">Ziel:</span>{' '}
              <span>{entry.target_type}{entry.target_id ? ` #${entry.target_id}` : ''}</span>
            </div>
          )}
          <div><span className="meta-key">Aktion:</span> <span>{entry.action}</span></div>
        </div>

        {fieldEntries.length > 0 && (
          <table className="activity-fields">
            <tbody>
              {fieldEntries.map(([key, val]) => {
                // Vorher/Nachher-Format aus server.update
                if (val && typeof val === 'object' && !Array.isArray(val)
                    && 'old' in (val as object) && 'new' in (val as object)) {
                  const ov = (val as { old: unknown; new: unknown });
                  return (
                    <tr key={key}>
                      <td className="field-key">{fieldLabels[key] ?? key}</td>
                      <td className="field-val">
                        <span className="diff-old">{formatValue(ov.old)}</span>
                        {' → '}
                        <span className="diff-new">{formatValue(ov.new)}</span>
                      </td>
                    </tr>
                  );
                }
                return (
                  <tr key={key}>
                    <td className="field-key">{fieldLabels[key] ?? key}</td>
                    <td className="field-val">{formatValue(val)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}

        {diff && (
          <div className="activity-diff">
            <div className="diff-header">
              Datei-Änderungen
              {d.diff_truncated ? <span className="diff-trunc"> (gekürzt auf 8 KB)</span> : null}
            </div>
            <pre className="diff-body">
              {diff.split('\n').map((line, i) => {
                let cls = 'diff-line';
                if (line.startsWith('+++') || line.startsWith('---')) cls += ' diff-file';
                else if (line.startsWith('@@')) cls += ' diff-hunk';
                else if (line.startsWith('+')) cls += ' diff-add';
                else if (line.startsWith('-')) cls += ' diff-remove';
                return (
                  <span key={i} className={cls}>{line || ' '}{'\n'}</span>
                );
              })}
            </pre>
          </div>
        )}
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 800 }}>
      <div className="page-header">
        <div>
          <h1>Aktivitäten</h1>
          <p>Audit-Log aller Aktionen{currentOrg ? ` — ${currentOrg.name}` : ''}</p>
        </div>
      </div>

      <div className="activity-list">
        {loading ? (
          <div className="empty-state"><p>Laden...</p></div>
        ) : logs.length === 0 ? (
          <div className="empty-state">
            <History size={40} strokeWidth={1.2} />
            <h3>Keine Aktivitäten</h3>
            <p>Hier werden alle Server-Aktionen protokolliert.</p>
          </div>
        ) : (
          logs.map((log) => {
            const Icon = actionIcons[log.action] ?? History;
            const hasDetails = !!(log.details && Object.keys(log.details).length > 0);
            const isOpen = expanded.has(log.id);
            return (
              <div key={log.id} className={`activity-row ${isOpen ? 'open' : ''}`}>
                <button
                  type="button"
                  className="activity-item"
                  onClick={() => hasDetails && toggle(log.id)}
                  disabled={!hasDetails}
                  aria-expanded={isOpen}
                >
                  <div className="activity-icon">
                    <Icon size={16} />
                  </div>
                  <div className="activity-content">
                    <span className="activity-text">
                      <strong>{log.username}</strong>{' '}
                      {actionLabels[log.action] ?? log.action}
                      {log.target_name && <> — <em>{log.target_name}</em></>}
                    </span>
                    {hasDetails && (
                      <span className="activity-details">
                        {formatSummary(log.action, log.details)}
                      </span>
                    )}
                    <span className="activity-time">{formatTime(log.created_at)}</span>
                  </div>
                  {hasDetails && (
                    <ChevronRight
                      size={16}
                      className={`activity-chevron ${isOpen ? 'rot' : ''}`}
                    />
                  )}
                </button>
                {isOpen && hasDetails && renderDetails(log)}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
