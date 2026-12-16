import { useEffect, useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { PanelLeft } from 'lucide-react';
import Rail from './Rail';
import ContextColumn from './ContextColumn';
import ConnectionHint from './ConnectionHint';
import SearchModal from '../components/Search/SearchModal';
import { useShellMode } from './useShellMode';
import './Shell.css';

/**
 * Gemeinsame Shell für Org- und Betreiber-Ebene: Rail, Kontextspalte, Inhalt.
 * Beide Routenbäume in App.tsx rendern dieselbe Komponente — der Modus kommt
 * aus der Route, nicht aus einem eigenen Zustand.
 */
export default function Shell() {
  const { mode, activeArea } = useShellMode();
  const location = useLocation();
  const operator = mode === 'operator';
  const hasCtx = activeArea !== undefined && activeArea.ctx !== 'none' && activeArea.ctx !== 'admin';

  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('ctxCollapsed') === 'true');
  const [sheetOpen, setSheetOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);

  // Modus als Klasse am body — nur dort schlägt die Cyan-Deklaration den
  // Inline-Akzent, den ThemeContext für die Rollenfarbe auf <html> setzt.
  useEffect(() => {
    document.body.classList.toggle('operator', operator);
    return () => document.body.classList.remove('operator');
  }, [operator]);

  // Das Blatt schließt bei jedem Seitenwechsel.
  useEffect(() => { setSheetOpen(false); }, [location.pathname]);

  /**
   * Der Schließknopf der Spalte bedeutet je nach Breite etwas anderes: auf
   * Mobil liegt die Spalte als Blatt über dem Inhalt und wird geschlossen, am
   * Desktop steht sie fest im Layout und wird eingeklappt. Vorher setzte er in
   * beiden Fällen nur `sheetOpen` — am Desktop war er damit wirkungslos.
   */
  function closeCtx() {
    if (window.innerWidth <= 900) { setSheetOpen(false); return; }
    setCollapsed(true);
    localStorage.setItem('ctxCollapsed', 'true');
  }

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes((e.target as HTMLElement)?.tagName);
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        setSearchOpen((v) => !v);
      }
      if (e.key === 'Escape') { setSearchOpen(false); setSheetOpen(false); }
      if (e.key === '[' && !typing && hasCtx) {
        setCollapsed((v) => {
          localStorage.setItem('ctxCollapsed', String(!v));
          return !v;
        });
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [hasCtx]);

  return (
    <div className={`shell ${operator ? 'shell--operator' : ''} ${collapsed ? 'shell--collapsed' : ''}`}>
      <a className="skip-link" href="#inhalt">Zum Inhalt springen</a>

      {searchOpen && <SearchModal onClose={() => setSearchOpen(false)} />}

      <Rail />

      {/* Bei ctx: 'none' wird die Spalte NICHT gerendert — sonst hingen ihre
          Fokusziele in der Tabulatorreihenfolge (Spec §9.3). */}
      {hasCtx && !collapsed && (
        <ContextColumn
          kind={activeArea.ctx}
          operator={operator}
          open={sheetOpen}
          onClose={closeCtx}
        />
      )}

      <main className="shell__main" id="inhalt" tabIndex={-1}>
        {hasCtx && (
          <button
            type="button"
            className="ctx__handle icon-btn"
            onClick={() => (window.innerWidth <= 900 ? setSheetOpen(true) : setCollapsed(false))}
            aria-label="Bereichsspalte öffnen"
          >
            <PanelLeft size={16} />
          </button>
        )}
        <ConnectionHint />
        <div key={location.pathname} className="page">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
