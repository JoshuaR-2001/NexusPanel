import { useEffect, useState, useMemo, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Plus, Pencil, Trash2, Copy, Globe, Lock, Box, Sparkles, Download, Upload, Package, BookOpen } from 'lucide-react';
import { api, showToast } from '../../../api/client';
import { useOrg } from '../../../context/OrgContext';
import type { Template, TemplateCard } from '../../../types';
import './Builder.css';

type Section = 'system' | 'private' | 'marketplace';

export default function BuilderList() {
  const navigate = useNavigate();
  const { currentOrg } = useOrg();
  const [templates, setTemplates] = useState<TemplateCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState<TemplateCard | null>(null);
  const importInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!currentOrg) return;
    load();
  }, [currentOrg?.id]);

  async function load() {
    if (!currentOrg) return;
    setLoading(true);
    try {
      const data = await api.get<TemplateCard[]>(`/api/orgs/${currentOrg.id}/templates`);
      setTemplates(Array.isArray(data) ? data : []);
    } finally {
      setLoading(false);
    }
  }

  const grouped = useMemo(() => {
    const out: Record<Section, TemplateCard[]> = { system: [], private: [], marketplace: [] };
    for (const t of templates) {
      if (t.scope === 'global' || t.visibility === 'system') out.system.push(t);
      else if (t.scope === 'marketplace') out.marketplace.push(t);
      else out.private.push(t);
    }
    return out;
  }, [templates]);

  async function doClone(t: TemplateCard) {
    if (!currentOrg) return;
    try {
      await api.post(`/api/orgs/${currentOrg.id}/templates/clone/${t.id}`, {});
      showToast('Template in deine Org kopiert', 'success');
      load();
    } catch {
      /* Toast vom API-Client */
    }
  }

  async function doDelete(t: TemplateCard) {
    if (!currentOrg || t.id === null) return;
    try {
      await api.delete(`/api/orgs/${currentOrg.id}/templates/${t.id}`);
      showToast(`'${t.name}' gelöscht`, 'success');
      setConfirmDelete(null);
      load();
    } catch {
      /* Toast vom API-Client */
    }
  }

  /**
   * Download eines Exports.
   *
   * `bundle=true` laedt das vollstaendige Bundle-ZIP (template.yaml plus
   * scripts/, files/, docs/), `false` die flache Einzel-YAML mit
   * aufgeloestem Startscript. Beide lassen sich wieder importieren.
   */
  async function doExport(t: TemplateCard, bundle: boolean) {
    if (!currentOrg || t.id === null) return;
    const suffix = bundle ? 'export.zip' : 'export';
    const filename = bundle ? `${t.slug}.nexus-bundle.zip` : `${t.slug}.nexus-template.yaml`;
    try {
      const res = await fetch(`/api/orgs/${currentOrg.id}/templates/${t.id}/${suffix}`, {
        credentials: 'include',
      });
      if (!res.ok) throw new Error(String(res.status));
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      showToast('Export fehlgeschlagen', 'error');
    }
  }

  /** Import: `.zip` geht als Bundle, `.yaml`/`.yml` als Kurzform. */
  async function doImport(file: File) {
    if (!currentOrg) return;
    const isZip = /\.zip$/i.test(file.name);
    try {
      let created: Template;
      if (isZip) {
        const form = new FormData();
        form.append('file', file);
        created = await api.postForm<Template>(
          `/api/orgs/${currentOrg.id}/templates/import-bundle`,
          form,
        );
      } else {
        const text = await file.text();
        created = await api.post<Template>(`/api/orgs/${currentOrg.id}/templates/import`, {
          yaml: text,
        });
      }
      showToast(`'${created.name}' importiert`, 'success');
      load();
    } catch {
      /* Toast vom API-Client */
    }
  }

  function VisIcon({ v }: { v: Template['visibility'] }) {
    if (v === 'system') return <Sparkles size={12} />;
    if (v === 'public') return <Globe size={12} />;
    return <Lock size={12} />;
  }

  function SectionBlock({ title, items, kind }: { title: string; items: TemplateCard[]; kind: Section }) {
    if (items.length === 0) return null;
    return (
      <div className="section">
        <div className="section-header">
          <h2>{title}</h2>
        </div>
        <div className="builder-grid">
          {items.map((t) => (
            <div key={`${kind}-${t.slug}-${t.id}`} className={`builder-card builder-card-${kind}`}>
              <div className="builder-card-head">
                <Box size={20} />
                <div>
                  <h3>{t.name}</h3>
                  <code>{t.slug}</code>
                </div>
                <span className={`builder-vis builder-vis-${t.visibility}`} title={t.visibility}>
                  <VisIcon v={t.visibility} />
                </span>
              </div>
              {t.description && <p>{t.description}</p>}
              <div className="builder-meta">
                <span>{(t.routing || 'tcp').toUpperCase()}</span>
                <span>·</span>
                <span title={t.image}>{t.image.split(':').slice(-1)[0] || 'latest'}</span>
                <span>·</span>
                <span>{t.tab_count} Tabs</span>
                {t.version > 1 && <><span>·</span><span>v{t.version}</span></>}
              </div>
              <div className="builder-card-actions">
                {kind === 'private' && t.id !== null && (
                  <>
                    <button className="btn btn-secondary btn-sm" onClick={() => navigate(`/templates/builder/${t.id}`)}>
                      <Pencil size={14} /> Bearbeiten
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => setConfirmDelete(t)}>
                      <Trash2 size={14} />
                    </button>
                  </>
                )}
                {(kind === 'system' || kind === 'marketplace') && (
                  <button className="btn btn-secondary btn-sm" onClick={() => doClone(t)}>
                    <Copy size={14} /> {kind === 'marketplace' ? 'Übernehmen' : 'Klonen'}
                  </button>
                )}
                {t.id !== null && (
                  <>
                    <button
                      className="btn btn-secondary btn-sm"
                      title="Als Bundle-ZIP exportieren (Config + Scripts + Doku)"
                      onClick={() => doExport(t, true)}
                    >
                      <Package size={14} /> ZIP
                    </button>
                    <button
                      className="btn btn-secondary btn-sm"
                      title="Als einzelne YAML exportieren (ohne Bundle-Dateien)"
                      onClick={() => doExport(t, false)}
                    >
                      <Download size={14} />
                    </button>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (!currentOrg) {
    return <div className="empty-state"><p>Bitte zuerst eine Organisation auswählen.</p></div>;
  }

  return (
    <div style={{ maxWidth: 1100 }}>
      <div className="page-header">
        <div>
          <h1>Template-Builder</h1>
          <p>Eigene Service-Templates anlegen, Marketplace-Vorlagen übernehmen.</p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary" onClick={() => navigate('/templates')}>
            Zur Auswahl
          </button>
          <button className="btn btn-secondary" onClick={() => navigate('/docs/templates')}>
            <BookOpen size={16} /> Dokumentation
          </button>
          <input
            ref={importInputRef}
            type="file"
            accept=".zip,.yaml,.yml"
            style={{ display: 'none' }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) doImport(file);
              e.target.value = '';
            }}
          />
          <button
            className="btn btn-secondary"
            title="Bundle-ZIP oder einzelne YAML importieren"
            onClick={() => importInputRef.current?.click()}
          >
            <Upload size={16} /> Importieren
          </button>
          <button className="btn btn-primary" onClick={() => navigate('/templates/builder/new')}>
            <Plus size={16} /> Neues Template
          </button>
        </div>
      </div>

      {loading ? (
        <div className="section"><div className="empty-state"><p>Laden…</p></div></div>
      ) : (
        <>
          <SectionBlock title="Eigene Templates" items={grouped.private} kind="private" />
          <SectionBlock title="System-Vorlagen" items={grouped.system} kind="system" />
          <SectionBlock title="Marketplace" items={grouped.marketplace} kind="marketplace" />
          {templates.length === 0 && (
            <div className="section"><div className="empty-state"><p>Keine Templates gefunden.</p></div></div>
          )}
        </>
      )}

      {confirmDelete && (
        <div className="modal-overlay" onClick={() => setConfirmDelete(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2>Template löschen?</h2>
            <p>
              "{confirmDelete.name}" wird unwiderruflich entfernt. Server, die das Template noch nutzen,
              blockieren das Löschen — sie müssen vorher migriert oder gelöscht werden.
            </p>
            <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 16 }}>
              <button className="btn btn-secondary" onClick={() => setConfirmDelete(null)}>
                Abbrechen
              </button>
              <button className="btn btn-danger" onClick={() => doDelete(confirmDelete)}>
                Endgültig löschen
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
