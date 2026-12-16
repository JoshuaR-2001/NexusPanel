import { useEffect, useMemo, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { Search, X } from 'lucide-react';
import { useOrg } from '../context/OrgContext';
import { useServerList } from '../hooks/useServerList';
import type { CtxKind } from './areas';
import type { Server } from '../types';
import { statusInfo } from '../utils/serverStatus';

interface Props {
  kind: CtxKind;
  operator: boolean;
  /** Auf Mobil ein überlagerndes Blatt (Spec §9.2). */
  open: boolean;
  onClose: () => void;
}

export default function ContextColumn({ kind, operator, open, onClose }: Props) {
  const { currentOrg, orgs } = useOrg();
  const location = useLocation();
  const [filter, setFilter] = useState('');

  // Filter beim Bereichswechsel leeren — ein stehengebliebener Filter aus
  // einem anderen Bereich wirkt wie eine leere Liste.
  useEffect(() => { setFilter(''); }, [kind]);

  return (
    <>
      {open && <div className="ctx-scrim" onClick={onClose} aria-hidden="true" />}
      <aside className={`ctx ${open ? 'open' : ''}`} aria-label="Bereichsinhalt">
        {/* Am Desktop klappt der Knopf die Spalte ein, auf Mobil schließt er
            das Blatt — beides erledigt `onClose` in Shell.tsx. */}
        <button type="button" className="ctx__close icon-btn icon-btn-sm" onClick={onClose} aria-label="Spalte schließen">
          <X size={15} />
        </button>

        <ContextBody
          kind={kind}
          operator={operator}
          filter={filter}
          setFilter={setFilter}
          orgCount={orgs.length}
          orgId={currentOrg?.id ?? 0}
          billingEnabled={currentOrg?.billing_enabled ?? false}
          pathname={location.pathname}
        />
      </aside>
    </>
  );
}

interface BodyProps {
  kind: CtxKind;
  operator: boolean;
  filter: string;
  setFilter: (v: string) => void;
  orgCount: number;
  orgId: number;
  billingEnabled: boolean;
  pathname: string;
}

function ContextBody(p: BodyProps) {
  if (p.operator && p.kind === 'orgs') return <OrgsList {...p} />;
  if (p.kind === 'servers') return <ServersList {...p} />;
  if (p.kind === 'templates') return <TemplatesList />;
  if (p.kind === 'settings') return <SettingsList {...p} />;
  return <SimpleHead title="Bereich" count="" />;
}

function SimpleHead({ title, count }: { title: string; count: string | number }) {
  return (
    <div className="ctx__title">
      <h2>{title}</h2>
      {count !== '' && <span className="ctx__n">{count}</span>}
    </div>
  );
}

function FilterField({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <div className="ctx__filter">
      <Search size={13} aria-hidden="true" />
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
      />
    </div>
  );
}

/* ---------- Server ---------- */
function ServersList(p: BodyProps) {
  const { servers, loading, error } = useServerList(p.orgId);
  const navigate = useNavigate();

  const shown = useMemo(
    () => servers.filter((s) => s.name.toLowerCase().includes(p.filter.toLowerCase())),
    [servers, p.filter],
  );
  const live = shown.filter((s) => s.status !== 'stopped');
  const dead = shown.filter((s) => s.status === 'stopped');

  const activeId = Number(p.pathname.match(/\/servers\/\d+\/(\d+)/)?.[1] ?? 0);

  return (
    <>
      <SimpleHead title="Server" count={servers.length} />
      <FilterField value={p.filter} onChange={p.setFilter} placeholder="Server filtern" />
      <div className="ctx__list">
        {loading && <RowSkeletons />}
        {!loading && error && <p className="ctx__empty" role="alert">Server konnten nicht geladen werden.</p>}
        {!loading && !error && shown.length === 0 && (
          <p className="ctx__empty">{p.filter ? 'Nichts gefunden.' : 'Noch keine Server.'}</p>
        )}
        {live.map((s, i) => (
          <ServerRow key={s.id} s={s} i={i} active={s.id === activeId} onPick={() => navigate(`/servers/${s.org_id}/${s.id}`)} />
        ))}
        {dead.length > 0 && <div className="ctx__group label-xs">Gestoppt</div>}
        {dead.map((s, i) => (
          <ServerRow key={s.id} s={s} i={live.length + i} dead active={s.id === activeId} onPick={() => navigate(`/servers/${s.org_id}/${s.id}`)} />
        ))}
      </div>
    </>
  );
}

function ServerRow({ s, i, dead, active, onPick }: { s: Server; i: number; dead?: boolean; active: boolean; onPick: () => void }) {
  return (
    <button
      type="button"
      className={`srow stag ${dead ? 'dead' : ''} ${active ? 'on' : ''}`}
      style={{ animationDelay: `${Math.min(i, 12) * 45}ms` }}
      onClick={onPick}
      aria-current={active ? 'true' : undefined}
    >
      <span className={`bar ${statusInfo(s.status).bar}`} aria-hidden="true" />
      <span className="nm">{s.name}</span>
      {/* Farbe ist nie alleiniger Bedeutungsträger. */}
      <span className="sr-only">{statusInfo(s.status).label}</span>
      <span className="mv">{s.template_name}</span>
    </button>
  );
}

/* ---------- Organisationen (Betreiber) ---------- */
function OrgsList(p: BodyProps) {
  const { orgs } = useOrg();
  const navigate = useNavigate();
  const shown = orgs.filter((o) => o.name.toLowerCase().includes(p.filter.toLowerCase()));
  const activeId = Number(p.pathname.match(/\/admin\/orgs\/(\d+)/)?.[1] ?? 0);

  return (
    <>
      <SimpleHead title="Organisationen" count={orgs.length} />
      <FilterField value={p.filter} onChange={p.setFilter} placeholder="Orgs filtern" />
      <div className="ctx__list">
        {shown.length === 0 && <p className="ctx__empty">Nichts gefunden.</p>}
        {shown.map((o, i) => (
          <button
            key={o.id}
            type="button"
            className={`srow stag ${o.id === activeId ? 'on' : ''}`}
            style={{ animationDelay: `${Math.min(i, 12) * 45}ms` }}
            onClick={() => navigate(`/admin/orgs/${o.id}`)}
          >
            <span className={`bar ${o.billing_enabled ? 'acc' : 'off'}`} aria-hidden="true" />
            <span className="nm">{o.name}</span>
          </button>
        ))}
      </div>
    </>
  );
}

/* ---------- Templates ---------- */
function TemplatesList() {
  return (
    <>
      <SimpleHead title="Templates" count="" />
      <div className="ctx__list">
        <div className="ctx__group label-xs">Verwalten</div>
        <NavLink to="/templates" end className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="bar acc" aria-hidden="true" />
          <span className="nm">Katalog</span>
        </NavLink>
        <NavLink to="/templates/builder" className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="bar acc" aria-hidden="true" />
          <span className="nm">Eigene Templates</span>
        </NavLink>
        <div className="ctx__group label-xs">Dokumentation</div>
        <NavLink to="/docs/templates" className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="bar off" aria-hidden="true" />
          <span className="nm">Template-Wiki</span>
        </NavLink>
        <NavLink to="/docs/multi-node" className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="bar off" aria-hidden="true" />
          <span className="nm">Regionen &amp; Nodes</span>
        </NavLink>
      </div>
    </>
  );
}

/* ---------- Einstellungen ---------- */
function SettingsList(p: BodyProps) {
  return (
    <>
      <SimpleHead title="Einstellungen" count="" />
      <div className="ctx__list">
        <NavLink to="/settings" end className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="nm">Allgemein</span>
        </NavLink>
        <NavLink to="/roles" className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
          <span className="nm">Rollen</span>
        </NavLink>
        {/* Billing ist pro Org abschaltbar (organizations.billing_enabled).
            Solange keine Org geladen ist, bleibt der Eintrag aus — sonst
            blitzt er bei deaktivierten Orgs kurz auf. */}
        {p.billingEnabled && (
          <NavLink to="/billing" className={({ isActive }) => `srow ${isActive ? 'on' : ''}`}>
            <span className="nm">Billing</span>
          </NavLink>
        )}
      </div>
    </>
  );
}

function RowSkeletons() {
  // Skelett in der Form des Ergebnisses — wenn die Daten kommen, springt nichts.
  return (
    <>
      {[0, 1, 2, 3].map((i) => (
        <div className="srow" key={i} style={{ cursor: 'default' }}>
          <div className="skel" style={{ width: 5, height: 22, borderRadius: 'var(--r-full)' }} />
          <div className="skel" style={{ flex: 1 }} />
          <div className="skel" style={{ width: 34 }} />
        </div>
      ))}
    </>
  );
}
