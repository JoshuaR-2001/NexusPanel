import { useCallback, useEffect, useState } from 'react';
import { ShieldAlert, RotateCw, Unlock, Search, X } from 'lucide-react';
import { api, showToast } from '../../api/client';
import './AdminSecurity.css';

interface Attempt {
  id: number;
  username: string;
  username_key: string;
  user_id: number | null;
  ip_address: string;
  user_agent: string | null;
  reason: string;
  created_at: string;
}

interface Lockout {
  id: number;
  scope: string;
  key: string;
  level: number;
  failed_count: number;
  locked_until: string | null;
  is_active: boolean;
  last_ip: string | null;
  last_username: string | null;
  updated_at: string;
}

interface Stats {
  failures_24h: number;
  failures_7d: number;
  successes_24h: number;
  active_lockouts: number;
  top_ips: { ip_address: string; count: number }[];
  top_usernames: { username: string; count: number }[];
  config: {
    max_failures: number;
    ip_max_failures: number;
    window_minutes: number;
    lock_durations_minutes: number[];
  };
}

// Die Gründe kommen als technische Schlüssel aus dem Backend
// (services/login_guard.REASON_*).
const REASON_LABELS: Record<string, string> = {
  bad_password: 'Falsches Passwort',
  unknown_user: 'Konto existiert nicht',
  inactive: 'Konto deaktiviert',
  locked: 'Während Sperre versucht',
  success: 'Erfolgreich',
};

const TIME_RANGES = [
  { label: 'Letzte 24 Stunden', value: '24' },
  { label: 'Letzte 7 Tage', value: '168' },
  { label: 'Letzte 30 Tage', value: '720' },
];

function formatDate(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('de-DE');
}

function remainingText(iso: string | null): string {
  if (!iso) return '—';
  const diffMs = new Date(iso).getTime() - Date.now();
  if (diffMs <= 0) return 'abgelaufen';
  const minutes = Math.ceil(diffMs / 60000);
  if (minutes < 60) return `noch ${minutes} Min.`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `noch ${hours} Std. ${rest} Min.` : `noch ${hours} Std.`;
}

export default function AdminSecurity() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [total, setTotal] = useState(0);
  const [lockouts, setLockouts] = useState<Lockout[]>([]);
  const [loading, setLoading] = useState(true);

  // Filter
  const [username, setUsername] = useState('');
  const [ipAddress, setIpAddress] = useState('');
  const [reason, setReason] = useState('');
  const [hours, setHours] = useState('168');
  const [page, setPage] = useState(1);
  const pageSize = 50;

  const loadAttempts = useCallback(() => {
    const params: Record<string, string> = {
      hours,
      page: String(page),
      page_size: String(pageSize),
      only_failures: 'true',
    };
    if (username.trim()) params.username = username.trim();
    if (ipAddress.trim()) params.ip_address = ipAddress.trim();
    if (reason) params.reason = reason;

    return api
      .get<{ total: number; items: Attempt[] }>('/api/admin/security/attempts', { params })
      .then((data) => {
        setAttempts(data.items ?? []);
        setTotal(data.total ?? 0);
      })
      .catch(() => {
        setAttempts([]);
        setTotal(0);
      });
  }, [username, ipAddress, reason, hours, page]);

  const loadSideData = useCallback(() => {
    return Promise.all([
      api
        .get<Stats>('/api/admin/security/stats')
        .then(setStats)
        .catch(() => setStats(null)),
      api
        .get<{ items: Lockout[] }>('/api/admin/security/lockouts', {
          params: { active_only: 'true' },
        })
        .then((data) => setLockouts(data.items ?? []))
        .catch(() => setLockouts([])),
    ]);
  }, []);

  useEffect(() => {
    setLoading(true);
    Promise.all([loadAttempts(), loadSideData()]).finally(() => setLoading(false));
  }, [loadAttempts, loadSideData]);

  function reload() {
    setLoading(true);
    Promise.all([loadAttempts(), loadSideData()]).finally(() => setLoading(false));
  }

  function resetFilters() {
    setUsername('');
    setIpAddress('');
    setReason('');
    setHours('168');
    setPage(1);
  }

  async function unlock(lock: Lockout) {
    const label = lock.scope === 'ip' ? `IP ${lock.key}` : `Konto „${lock.key}"`;
    if (!confirm(`Sperre für ${label} wirklich aufheben?`)) return;
    try {
      await api.post('/api/admin/security/unlock', { scope: lock.scope, key: lock.key });
      showToast(`Sperre für ${label} aufgehoben.`, 'success');
      reload();
    } catch {
      // Fehlermeldung kommt bereits als Toast aus dem API-Client.
    }
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="admin-security page-transition">
      <div className="security-header">
        <div>
          <h2>
            <ShieldAlert size={20} /> Login-Sicherheit
          </h2>
          <p className="security-subtitle">
            Fehlgeschlagene Anmeldeversuche und aktive Sperren. Sichtbar nur für Super-Admins.
          </p>
        </div>
        <button className="btn btn-secondary btn-compact" onClick={reload}>
          <RotateCw size={14} /> Aktualisieren
        </button>
      </div>

      {/* Kennzahlen */}
      <div className="security-stats stagger-item">
        <div className="security-stat">
          <span className="security-stat-value">{stats?.failures_24h ?? '—'}</span>
          <span className="security-stat-label">Fehlversuche (24 h)</span>
        </div>
        <div className="security-stat">
          <span className="security-stat-value">{stats?.failures_7d ?? '—'}</span>
          <span className="security-stat-label">Fehlversuche (7 Tage)</span>
        </div>
        <div className="security-stat">
          <span className="security-stat-value">{stats?.successes_24h ?? '—'}</span>
          <span className="security-stat-label">Erfolgreiche Logins (24 h)</span>
        </div>
        <div
          className={`security-stat${stats?.active_lockouts ? ' security-stat-alert' : ''}`}
        >
          <span className="security-stat-value">{stats?.active_lockouts ?? '—'}</span>
          <span className="security-stat-label">Aktive Sperren</span>
        </div>
      </div>

      {stats && (
        <p className="security-config-hint">
          Sperre nach {stats.config.max_failures} Fehlversuchen je Konto bzw.{' '}
          {stats.config.ip_max_failures} je IP innerhalb von {stats.config.window_minutes} Minuten.
          Sperrdauer je Stufe: {stats.config.lock_durations_minutes.join(' → ')} Minuten.
        </p>
      )}

      {/* Aktive Sperren */}
      <section className="security-section">
        <h3>Aktive Sperren</h3>
        {lockouts.length === 0 ? (
          <div className="empty-state">
            <p>Derzeit ist nichts gesperrt.</p>
          </div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Bereich</th>
                  <th>Schlüssel</th>
                  <th>Stufe</th>
                  <th>Fehlversuche</th>
                  <th>Gesperrt bis</th>
                  <th>Letzte IP</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {lockouts.map((lock) => (
                  <tr key={lock.id}>
                    <td>
                      <span className={`security-scope security-scope-${lock.scope}`}>
                        {lock.scope === 'ip' ? 'IP' : 'Konto'}
                      </span>
                    </td>
                    <td className="security-mono">{lock.key}</td>
                    <td>{lock.level}</td>
                    <td>{lock.failed_count}</td>
                    <td>
                      {formatDate(lock.locked_until)}
                      <span className="security-remaining">{remainingText(lock.locked_until)}</span>
                    </td>
                    <td className="security-mono">{lock.last_ip ?? '—'}</td>
                    <td>
                      <button
                        className="btn btn-secondary btn-compact"
                        onClick={() => unlock(lock)}
                      >
                        <Unlock size={14} /> Entsperren
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Auffälligste Quellen */}
      {stats && (stats.top_ips.length > 0 || stats.top_usernames.length > 0) && (
        <section className="security-section">
          <h3>Auffälligste Quellen (24 h)</h3>
          <div className="security-tops">
            <div>
              <h4>IP-Adressen</h4>
              {stats.top_ips.length === 0 ? (
                <p className="security-muted">Keine Fehlversuche.</p>
              ) : (
                <ul className="security-top-list">
                  {stats.top_ips.map((row) => (
                    <li key={row.ip_address}>
                      <button
                        className="security-link"
                        onClick={() => {
                          setIpAddress(row.ip_address);
                          setPage(1);
                        }}
                      >
                        {row.ip_address}
                      </button>
                      <span>{row.count}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h4>Benutzernamen</h4>
              {stats.top_usernames.length === 0 ? (
                <p className="security-muted">Keine Fehlversuche.</p>
              ) : (
                <ul className="security-top-list">
                  {stats.top_usernames.map((row) => (
                    <li key={row.username}>
                      <button
                        className="security-link"
                        onClick={() => {
                          setUsername(row.username);
                          setPage(1);
                        }}
                      >
                        {row.username}
                      </button>
                      <span>{row.count}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Protokoll */}
      <section className="security-section">
        <h3>Fehlgeschlagene Anmeldeversuche</h3>

        <div className="security-filters">
          <div className="security-filter">
            <Search size={14} />
            <input
              type="text"
              placeholder="Benutzername"
              value={username}
              onChange={(e) => {
                setUsername(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="security-filter">
            <Search size={14} />
            <input
              type="text"
              placeholder="IP-Adresse"
              value={ipAddress}
              onChange={(e) => {
                setIpAddress(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <select
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
              setPage(1);
            }}
          >
            <option value="">Alle Gründe</option>
            {Object.entries(REASON_LABELS)
              .filter(([key]) => key !== 'success')
              .map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
          </select>
          <select
            value={hours}
            onChange={(e) => {
              setHours(e.target.value);
              setPage(1);
            }}
          >
            {TIME_RANGES.map((range) => (
              <option key={range.value} value={range.value}>
                {range.label}
              </option>
            ))}
          </select>
          <button className="btn btn-secondary btn-compact" onClick={resetFilters}>
            <X size={14} /> Zurücksetzen
          </button>
        </div>

        {loading ? (
          <div className="empty-state">
            <p>Laden…</p>
          </div>
        ) : attempts.length === 0 ? (
          <div className="empty-state">
            <p>Keine Fehlversuche im gewählten Zeitraum.</p>
          </div>
        ) : (
          <>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Zeitpunkt</th>
                    <th>Benutzername</th>
                    <th>IP-Adresse</th>
                    <th>Grund</th>
                    <th>Client</th>
                  </tr>
                </thead>
                <tbody>
                  {attempts.map((attempt) => (
                    <tr key={attempt.id}>
                      <td>{formatDate(attempt.created_at)}</td>
                      <td className="security-mono">
                        {attempt.username || '—'}
                        {attempt.user_id === null && (
                          <span className="security-tag" title="Zu diesem Namen gibt es kein Konto">
                            unbekannt
                          </span>
                        )}
                      </td>
                      <td className="security-mono">{attempt.ip_address}</td>
                      <td>{REASON_LABELS[attempt.reason] ?? attempt.reason}</td>
                      <td className="security-agent" title={attempt.user_agent ?? ''}>
                        {attempt.user_agent ?? '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="security-pagination">
              <button
                className="btn btn-secondary btn-compact"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Zurück
              </button>
              <span>
                Seite {page} von {totalPages} · {total} Einträge
              </span>
              <button
                className="btn btn-secondary btn-compact"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Weiter
              </button>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
