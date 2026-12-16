import { useRef, useState, type KeyboardEvent } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { Shield, CircleUser, UserCircle, LogOut } from 'lucide-react';
import { useShellMode } from './useShellMode';
import { isOperator } from '../utils/auth';
import Notifications from './Notifications';
import OrgSwitcher from './OrgSwitcher';

/**
 * Icon-Rail, 68 px. Logo oben, Bereiche darunter, unten abgesetzt der
 * Modusschalter und das Benutzer-Menü (Spec §4.1, Maße aus dem Prototyp).
 */
export default function Rail() {
  const { mode, areas, activeArea } = useShellMode();
  const navigate = useNavigate();
  const operator = mode === 'operator';
  const [menuOpen, setMenuOpen] = useState(false);
  const navRef = useRef<HTMLElement>(null);

  // Pfeiltasten bewegen den Fokus innerhalb der Rail (Spec §9.3).
  function onKeyDown(e: KeyboardEvent<HTMLElement>) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const items = Array.from(
      e.currentTarget.querySelectorAll<HTMLElement>('[data-rail-item]'),
    );
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (i === -1) return;
    e.preventDefault();
    const next =
      e.key === 'ArrowDown' ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
    items[next].focus();
  }

  async function logout() {
    try {
      await fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
    } catch {
      // Endpunkt nicht erreichbar — trotzdem lokal abmelden
    }
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
    window.location.href = '/login';
  }

  return (
    <nav
      className="rail"
      aria-label={operator ? 'Betreiber-Bereiche' : 'Bereiche'}
      onKeyDown={onKeyDown}
      ref={navRef}
    >
      <div className="rail__logo" aria-hidden="true">
        {operator ? <Shield size={20} /> : 'N'}
      </div>

      {/* Der Org-Wechsel gehört in die Rail, nicht in die Kontextspalte: die
          fehlt in Bereichen mit ctx: 'none' (Übersicht), dort war vorher kein
          Wechsel möglich. */}
      <OrgSwitcher operator={operator} />
      <div className="rail__sep" />

      {areas.map((a) => (
        <NavLink
          key={a.id}
          to={a.to}
          data-rail-item
          className={`rail__icn ${activeArea?.id === a.id ? 'on' : ''}`}
          aria-current={activeArea?.id === a.id ? 'page' : undefined}
        >
          <a.icon size={18} aria-hidden="true" />
          <span className="rail__tip" aria-hidden="true">{a.label}</span>
          <span className="sr-only">{a.label}</span>
        </NavLink>
      ))}

      <div className="rail__spacer" />
      <div className="rail__sep" />

      {isOperator() && (
        <button
          type="button"
          data-rail-item
          role="switch"
          aria-checked={operator}
          aria-label="Betreiber-Ebene"
          className={`rail__icn ${operator ? 'on' : ''}`}
          onClick={() => navigate(operator ? '/' : '/admin/dashboard')}
        >
          <Shield size={18} aria-hidden="true" />
          <span className="rail__tip" aria-hidden="true">
            {operator ? 'Zurück zur Org-Ebene' : 'Betreiber-Ebene'}
          </span>
        </button>
      )}

      <Notifications />

      <div className="rail__account">
        <button
          type="button"
          data-rail-item
          className={`rail__icn ${menuOpen ? 'on' : ''}`}
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          aria-label="Konto"
          onClick={() => setMenuOpen((v) => !v)}
        >
          <CircleUser size={18} aria-hidden="true" />
          {!menuOpen && <span className="rail__tip" aria-hidden="true">Konto</span>}
        </button>

        {menuOpen && (
          <>
            {/* Fängt Klicks außerhalb ab, ohne die Rail zu überdecken. */}
            <div className="menu-catcher" onClick={() => setMenuOpen(false)} />
            <div className="menu rail__menu" role="menu" onKeyDown={(e) => e.key === 'Escape' && setMenuOpen(false)}>
              <NavLink to="/profile" role="menuitem" className="menu__item" onClick={() => setMenuOpen(false)}>
                <UserCircle size={15} aria-hidden="true" />
                <span>Profil</span>
              </NavLink>
              <div className="menu__sep" />
              <button type="button" role="menuitem" className="menu__item danger" onClick={() => void logout()}>
                <LogOut size={15} aria-hidden="true" />
                <span>Abmelden</span>
              </button>
            </div>
          </>
        )}
      </div>
    </nav>
  );
}
