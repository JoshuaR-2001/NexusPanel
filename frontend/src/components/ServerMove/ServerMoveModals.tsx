import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import Modal from '../Modal/Modal';
import { api, showToast } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { OrgRegion, Server } from '../../types';

interface ServerRef {
  id: number;
  org_id: number;
  name: string;
}

const selectStyle = { background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' };

/** Ist der angemeldete Nutzer Betreiber? Nur für Hinweise/Links — keine Sicherheitsentscheidung. */
function isOperator(): boolean {
  try {
    const raw = document.cookie.split('; ').find((c) => c.startsWith('nx_user='));
    if (!raw) return false;
    const role = JSON.parse(decodeURIComponent(raw.split('=').slice(1).join('='))).role;
    return role === 'super_admin';
  } catch {
    return false;
  }
}

/**
 * Server in eine andere Region umziehen (gleiche Organisation).
 *
 * Erscheint immer — auch wenn es (noch) kein Ziel gibt. Dann erklärt der Dialog,
 * warum, statt die Funktion einfach zu verstecken.
 */
export function MigrateServerModal({
  server,
  currentRegionId,
  onClose,
  onStarted,
}: {
  server: ServerRef;
  currentRegionId: number | null;
  onClose: () => void;
  onStarted: (server: Server) => void;
}) {
  const [regions, setRegions] = useState<OrgRegion[] | null>(null);
  const [regionId, setRegionId] = useState<number | ''>('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .get<OrgRegion[]>(`/api/orgs/${server.org_id}/regions`, { silent: true })
      .then(setRegions)
      .catch(() => setRegions([]));
  }, [server.org_id]);

  const targets = (regions ?? []).filter((r) => r.id !== currentRegionId);
  const current = (regions ?? []).find((r) => r.id === currentRegionId);

  async function submit() {
    if (!regionId) return;
    setBusy(true);
    try {
      const s = await api.post<Server>(`/api/orgs/${server.org_id}/servers/${server.id}/migrate`, { region_id: regionId });
      showToast('Umzug gestartet — der Server ist währenddessen aus.', 'info');
      onStarted(s);
    } catch {
      /* Meldung kommt aus dem API-Client */
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={`Server umziehen — ${server.name}`} open onClose={onClose}>
      {regions === null ? (
        <p>Lade Regionen…</p>
      ) : targets.length === 0 ? (
        <>
          <p>
            Für diese Organisation ist keine weitere Region freigegeben
            {current ? <> — der Server liegt in „{current.name}“</> : null}. Ein Umzug ist erst möglich, wenn der
            Betreiber eine zweite Region freigibt.
          </p>
          {isOperator() && (
            <p>
              <Link to={`/admin/orgs/${server.org_id}?tab=limits`}>Regionen dieser Organisation festlegen</Link>
              {' · '}
              <Link to="/admin/nodes">Regionen &amp; Nodes</Link>
            </p>
          )}
          <div className="modal-actions">
            <button className="btn btn-secondary" onClick={onClose}>Schließen</button>
          </div>
        </>
      ) : (
        <>
          <p>
            Der Server wird gestoppt, mit allen Daten in die gewählte Region kopiert und dort wieder gestartet. Schlägt
            etwas fehl, bleibt er unverändert am alten Ort.
          </p>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Zielregion</label>
            <select value={regionId} onChange={(e) => setRegionId(e.target.value ? Number(e.target.value) : '')} style={selectStyle}>
              <option value="">Region wählen…</option>
              {targets.map((r) => (
                <option key={r.id} value={r.id} disabled={!r.available}>
                  {r.name}{!r.available ? ' — derzeit nicht erreichbar' : ''}
                </option>
              ))}
            </select>
            <small style={{ color: 'var(--txt-mut)' }}>
              {current ? `Aktuell: ${current.name}. ` : ''}
              Die Adresse des Servers kann sich ändern. Bei eigener Domain muss der DNS-Eintrag auf die neue Region zeigen.
            </small>
          </div>
          <div className="modal-actions">
            <button className="btn btn-secondary" onClick={onClose}>Abbrechen</button>
            <button className="btn btn-primary" onClick={submit} disabled={!regionId || busy}>Umziehen</button>
          </div>
        </>
      )}
    </Modal>
  );
}

/** Server an eine andere Organisation übertragen. */
export function TransferServerModal({
  server,
  onClose,
  onDone,
}: {
  server: ServerRef;
  onClose: () => void;
  onDone: (server: Server) => void;
}) {
  const { orgs } = useOrg();
  const [targetOrgId, setTargetOrgId] = useState<number | ''>('');
  const [busy, setBusy] = useState(false);
  const targets = orgs.filter((o) => o.id !== server.org_id);

  async function submit() {
    if (!targetOrgId) return;
    setBusy(true);
    try {
      const s = await api.post<Server>(`/api/orgs/${server.org_id}/servers/${server.id}/transfer`, { target_org_id: targetOrgId });
      showToast('Server erfolgreich übertragen', 'success');
      onDone(s);
    } catch {
      /* Meldung kommt aus dem API-Client */
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={`Server übertragen — ${server.name}`} open onClose={onClose}>
      {targets.length === 0 ? (
        <>
          <p>Du gehörst keiner weiteren Organisation an, an die der Server übertragen werden könnte.</p>
          <div className="modal-actions">
            <button className="btn btn-secondary" onClick={onClose}>Schließen</button>
          </div>
        </>
      ) : (
        <>
          <p>
            Der Server wechselt mit allen Daten die Organisation und zählt danach zu deren Kontingent. Er bleibt in
            seiner Region.
          </p>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Ziel-Organisation</label>
            <select value={targetOrgId} onChange={(e) => setTargetOrgId(e.target.value ? Number(e.target.value) : '')} style={selectStyle}>
              <option value="">Organisation wählen…</option>
              {targets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <small style={{ color: 'var(--txt-mut)' }}>
              Die Ziel-Organisation muss die Region des Servers nutzen dürfen und genug freies Kontingent haben —
              sonst vorher in eine gemeinsame Region umziehen.
            </small>
          </div>
          <div className="modal-actions">
            <button className="btn btn-secondary" onClick={onClose}>Abbrechen</button>
            <button className="btn btn-primary" onClick={submit} disabled={!targetOrgId || busy}>Übertragen</button>
          </div>
        </>
      )}
    </Modal>
  );
}
