import type { DraftTemplate } from '../BuilderForm';

interface Props {
  draft: DraftTemplate;
  setDraft: (d: DraftTemplate) => void;
  isEdit: boolean;
}

const CATEGORIES = ['minecraft', 'palworld', 'factorio', 'satisfactory', 'runner', 'webserver', 'database', 'tool', 'custom'];

export default function BuilderBasics({ draft, setDraft, isEdit }: Props) {
  const set = <K extends keyof DraftTemplate>(k: K, v: DraftTemplate[K]) => setDraft({ ...draft, [k]: v });

  return (
    <div className="builder-form">
      <div className="form-row">
        <div className="form-group">
          <label>Name</label>
          <input
            type="text"
            value={draft.name}
            onChange={(e) => set('name', e.target.value)}
            placeholder="Mein Service"
          />
        </div>
        <div className="form-group">
          <label>Slug {isEdit && <small>(nach Anlage nicht änderbar)</small>}</label>
          <input
            type="text"
            value={draft.slug}
            disabled={isEdit}
            onChange={(e) => set('slug', e.target.value.toLowerCase())}
            placeholder="mein-service"
            pattern="[a-z0-9][a-z0-9_-]*"
          />
        </div>
      </div>

      <div className="form-group">
        <label>Beschreibung</label>
        <textarea
          rows={3}
          value={draft.description}
          onChange={(e) => set('description', e.target.value)}
          placeholder="Worum geht's bei diesem Template?"
        />
      </div>

      <div className="form-row">
        <div className="form-group">
          <label>Kategorie</label>
          <select value={draft.category} onChange={(e) => set('category', e.target.value)}>
            <option value="">— ohne —</option>
            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        <div className="form-group">
          <label>Icon (Lucide-Name)</label>
          <input
            type="text"
            value={draft.icon}
            onChange={(e) => set('icon', e.target.value)}
            placeholder="z. B. Box, Cpu, Database"
          />
        </div>
      </div>

      <div className="form-row">
        <div className="form-group">
          <label>Sichtbarkeit</label>
          <select
            value={draft.visibility}
            onChange={(e) => set('visibility', e.target.value as DraftTemplate['visibility'])}
          >
            <option value="private">Privat — nur in dieser Org</option>
            <option value="public">Marketplace — andere Orgs können klonen</option>
          </select>
        </div>
        <div className="form-group">
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 26 }}>
            <input
              type="checkbox"
              checked={draft.beta}
              onChange={(e) => set('beta', e.target.checked)}
            />
            Beta-Markierung anzeigen
          </label>
        </div>
      </div>
    </div>
  );
}
