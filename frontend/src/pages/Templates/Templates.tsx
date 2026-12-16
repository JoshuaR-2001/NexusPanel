import { useEffect, useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { FileCode2, ArrowRight, Wrench, BookOpen, Sparkles, Lock, Globe } from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import './Templates.css';

/**
 * Server-Erstellung — Template-Auswahl.
 *
 * Wichtig: die Liste wird MIT `org_id` geladen. Ohne den Parameter
 * liefert `GET /api/templates` ausschliesslich System-Templates —
 * eigene Builder-Templates und Marketplace-Vorlagen fehlten dadurch in
 * der Auswahl, obwohl der Server-Erstellpfad sie laengst unterstuetzt.
 */

type Scope = 'org' | 'global' | 'marketplace';

const SCOPE_LABEL: Record<Scope, string> = {
  org: 'Eigenes Template',
  global: 'System-Vorlage',
  marketplace: 'Marketplace',
};

export default function Templates() {
  const [templates, setTemplates] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();
  const { currentOrg } = useOrg();

  useEffect(() => {
    setLoading(true);
    // Ohne Org sieht der Nutzer weiterhin die System-Vorlagen.
    const query = currentOrg ? `?org_id=${currentOrg.id}` : '';
    api.get<any[]>(`/api/templates${query}`)
      .then((data) => setTemplates(Array.isArray(data) ? data : []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [currentOrg?.id]);

  // Eigene Templates zuerst — wer eins gebaut hat, sucht meist danach.
  const ordered = useMemo(() => {
    const rank: Record<string, number> = { org: 0, global: 1, marketplace: 2 };
    return [...templates].sort(
      (a, b) => (rank[a.scope] ?? 9) - (rank[b.scope] ?? 9) || String(a.name).localeCompare(String(b.name)),
    );
  }, [templates]);

  function ScopeBadge({ scope }: { scope: string }) {
    const s = (scope as Scope) || 'global';
    const Icon = s === 'org' ? Lock : s === 'marketplace' ? Globe : Sparkles;
    return (
      <span className={`template-scope template-scope-${s}`}>
        <Icon size={11} /> {SCOPE_LABEL[s] ?? s}
      </span>
    );
  }

  return (
    <div style={{ maxWidth: 1100 }}>
      <div className="page-header">
        <div>
          <h1>Server erstellen</h1>
          <p>Waehle ein Game-Server-Template</p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={() => navigate('/docs/templates')}>
            <BookOpen size={16} /> Dokumentation
          </button>
          <button className="btn btn-secondary" onClick={() => navigate('/templates/builder')}>
            <Wrench size={16} /> Templates verwalten
          </button>
        </div>
      </div>

      {loading ? (
        <div className="section"><div className="empty-state"><p>Laden...</p></div></div>
      ) : (
        <div className="template-grid">
          {ordered.map((t) => (
            <button
              key={`${t.scope}-${t.slug}-${t.id ?? 'yaml'}`}
              className="template-card"
              onClick={() => navigate(`/templates/${t.slug}/create`)}
            >
              <div className="template-header">
                <FileCode2 size={24} />
                <ScopeBadge scope={t.scope} />
              </div>
              <h3>{t.name}</h3>
              <p>{t.description}</p>
              <div className="template-footer">
                <span className="template-meta">
                  {t.category && <span className="template-category">{t.category}</span>}
                  {(t.routing || 'tcp').toUpperCase()} · {t.image.split(':')[1] || 'latest'}
                </span>
                <ArrowRight size={16} />
              </div>
            </button>
          ))}
          {ordered.length === 0 && (
            <div className="empty-state">
              <p>Keine Templates vorhanden.</p>
              <button className="btn btn-secondary" onClick={() => navigate('/docs/templates')}>
                <BookOpen size={16} /> Wie schreibe ich ein Template?
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
