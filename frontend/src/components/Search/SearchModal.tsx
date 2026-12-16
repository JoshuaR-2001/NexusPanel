import { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search, Server, Users, Building2, X } from 'lucide-react';
import { api } from '../../api/client';
import './SearchModal.css';

interface SearchResults {
  servers: { id: number; org_id: number; name: string; status: string; domain: string | null; template_name: string }[];
  users: { id: number; username: string; email: string; global_role: string }[];
  organizations: { id: number; name: string; slug: string }[];
}

export default function SearchModal({ onClose }: { onClose: () => void }) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResults | null>(null);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!query.trim()) { setResults(null); return; }
    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const res = await api.get<SearchResults>(`/api/search?q=${encodeURIComponent(query)}`);
        // Sicherer Zugriff, falls API falsches Format zurückgibt
        const safeResults: SearchResults = {
          servers: Array.isArray(res?.servers) ? res.servers : [],
          users: Array.isArray(res?.users) ? res.users : [],
          organizations: Array.isArray(res?.organizations) ? res.organizations : []
        };
        setResults(safeResults);
      } catch { setResults(null); }
      finally { setLoading(false); }
    }, 300);
    return () => clearTimeout(timer);
  }, [query]);

  function go(path: string) {
    navigate(path);
    onClose();
  }

  const hasResults = results && (results.servers.length > 0 || results.users.length > 0 || results.organizations.length > 0);

  return (
    <div className="search-overlay" onClick={onClose}>
      <div className="search-modal" onClick={(e) => e.stopPropagation()}>
        <div className="search-input-row">
          <Search size={18} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Server, Benutzer oder Organisation suchen..."
          />
          <button className="search-close" onClick={onClose}><X size={16} /></button>
        </div>

        {loading && <div className="search-loading">Suche...</div>}

        {results && !loading && (
          <div className="search-results">
            {!hasResults && query && <div className="search-empty">Keine Ergebnisse für &quot;{query}&quot;</div>}

            {results.servers.length > 0 && (
              <div className="search-group">
                <div className="search-group-label"><Server size={14} /> Server</div>
                {results.servers.map((s) => (
                  <button key={s.id} className="search-item" onClick={() => go(`/servers/${s.org_id}/${s.id}`)}>
                    <span className="search-item-name">{s.name}</span>
                    <span className="search-item-meta">{s.template_name} · {s.status}{s.domain ? ` · ${s.domain}` : ''}</span>
                  </button>
                ))}
              </div>
            )}

            {results.users.length > 0 && (
              <div className="search-group">
                <div className="search-group-label"><Users size={14} /> Benutzer</div>
                {results.users.map((u) => (
                  <button key={u.id} className="search-item" onClick={() => go('/admin/users')}>
                    <span className="search-item-name">{u.username}</span>
                    <span className="search-item-meta">{u.email} · {u.global_role}</span>
                  </button>
                ))}
              </div>
            )}

            {results.organizations.length > 0 && (
              <div className="search-group">
                <div className="search-group-label"><Building2 size={14} /> Organisationen</div>
                {results.organizations.map((o) => (
                  <button key={o.id} className="search-item" onClick={() => go('/admin/orgs')}>
                    <span className="search-item-name">{o.name}</span>
                    <span className="search-item-meta">{o.slug}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="search-hint">Tipp: <kbd>Ctrl</kbd> + <kbd>K</kbd> zum Öffnen</div>
      </div>
    </div>
  );
}
