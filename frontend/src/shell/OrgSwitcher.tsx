import { useState, type KeyboardEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Shield, Check } from 'lucide-react';
import { useOrg } from '../context/OrgContext';

/**
 * Org-Wechsel als Eintrag der Icon-Rail. Er saß früher im Kopf der
 * Kontextspalte — die fehlt aber in Bereichen mit `ctx: 'none'` (Übersicht,
 * Aktivitäten), sodass dort kein Wechsel möglich war. In der Rail ist er in
 * jedem Bereich erreichbar.
 *
 * Der Knopf folgt dem Muster von `rail__account`: `rail__icn` + Tooltip +
 * Menü, Klicks außerhalb fängt der `menu-catcher`.
 *
 * Im Betreiber-Modus steht statt einer Org „Alle Organisationen" — in fest
 * verdrahtetem Cyan, nicht in var(--acc), damit der Marker auch bei aktiver
 * Rollenfarbe cyan bleibt (Spec §9.4).
 */
export default function OrgSwitcher({ operator }: { operator: boolean }) {
  const { orgs, currentOrg, setCurrentOrgId } = useOrg();
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(0);
  const navigate = useNavigate();

  if (operator) {
    return (
      <div className="rail__icn rail__org rail__org--operator" aria-label="Betreiber-Ebene">
        <Shield size={17} aria-hidden="true" />
        <span className="rail__tip" aria-hidden="true">Alle Organisationen</span>
      </div>
    );
  }

  if (orgs.length === 0) {
    return (
      <div className="rail__icn rail__org" style={{ opacity: .45 }}>
        <span className="rail__org__av" aria-hidden="true">–</span>
        <span className="rail__tip" aria-hidden="true">Keine Organisation</span>
        <span className="sr-only">Keine Organisation</span>
      </div>
    );
  }

  function choose(id: number) {
    setCurrentOrgId(id);
    setOpen(false);
    // Beim Org-Wechsel immer aufs Dashboard — org-spezifische Detailseiten
    // (Server, Tickets, …) wären sonst veraltet.
    navigate('/');
  }

  // Pfeiltasten steuern das Menü. Ohne stopPropagation würde die Rail den
  // Fokus stattdessen zum nächsten Rail-Eintrag schieben.
  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (!open) return;
    if (e.key === 'Escape') { setOpen(false); return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      setCursor((c) => (e.key === 'ArrowDown'
        ? (c + 1) % orgs.length
        : (c - 1 + orgs.length) % orgs.length));
    }
    if (e.key === 'Enter' && orgs[cursor]) { e.preventDefault(); choose(orgs[cursor].id); }
  }

  const label = currentOrg?.name ?? 'Organisation wählen';

  return (
    <div className="rail__org-box" onKeyDown={onKeyDown}>
      <button
        type="button"
        data-rail-item
        className={`rail__icn rail__org ${open ? 'on' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Organisation: ${label}`}
        onClick={() => {
          setOpen((v) => !v);
          setCursor(Math.max(0, orgs.findIndex((o) => o.id === currentOrg?.id)));
        }}
      >
        <span className="rail__org__av" aria-hidden="true">
          {(currentOrg?.name ?? '?').charAt(0).toUpperCase()}
        </span>
        {!open && <span className="rail__tip" aria-hidden="true">{label}</span>}
      </button>

      {open && (
        <>
          <div className="menu-catcher" onClick={() => setOpen(false)} />
          <div className="menu rail__org-menu" role="listbox" aria-label="Organisation wählen">
            {orgs.map((o, i) => (
              <button
                key={o.id}
                type="button"
                role="option"
                aria-selected={o.id === currentOrg?.id}
                className={`menu__item ${i === cursor ? 'on' : ''}`}
                onMouseEnter={() => setCursor(i)}
                onClick={() => choose(o.id)}
              >
                <span className="org-switch__av" aria-hidden="true">
                  {o.name.charAt(0).toUpperCase()}
                </span>
                <span className="org-switch__nm">{o.name}</span>
                {o.id === currentOrg?.id && <Check size={14} aria-hidden="true" />}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
