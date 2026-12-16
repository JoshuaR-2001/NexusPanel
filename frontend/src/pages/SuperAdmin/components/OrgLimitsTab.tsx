import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, showToast } from '../../../api/client';
import type { AdminRegion } from '../AdminNodes';

interface OrgLimits {
  max_cpu_cores: number;
  max_ram_mb: number;
  max_containers: number;
}

/**
 * Kontingent und erlaubte Regionen einer Organisation.
 *
 * Das Kontingent gilt über ALLE Regionen zusammen; hier wird es nur angezeigt
 * (bearbeitet wird es in der Organisationsliste). Die Regionen legt der
 * Betreiber hier fest.
 */
export default function OrgLimitsTab({ orgId }: { orgId: number }) {
  const [limits, setLimits] = useState<OrgLimits | null>(null);
  const [regions, setRegions] = useState<AdminRegion[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [saved, setSaved] = useState<Set<number>>(new Set());
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api.get<OrgLimits>(`/api/orgs/${orgId}`).then(setLimits).catch(() => {});
    api.get<{ regions: AdminRegion[] }>('/api/admin/regions').then((r) => setRegions(r.regions)).catch(() => {});
    api
      .get<{ region_ids: number[] }>(`/api/admin/orgs/${orgId}/regions`)
      .then((r) => {
        setSelected(new Set(r.region_ids));
        setSaved(new Set(r.region_ids));
      })
      .catch(() => {});
  }, [orgId]);

  function toggle(id: number) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function save() {
    setSaving(true);
    try {
      const res = await api.put<{ region_ids: number[] }>(`/api/admin/orgs/${orgId}/regions`, { region_ids: [...selected] });
      setSaved(new Set(res.region_ids));
      setSelected(new Set(res.region_ids));
      showToast('Regionen gespeichert', 'success');
    } catch {
      /* Toast kommt aus dem API-Client */
    } finally {
      setSaving(false);
    }
  }

  const dirty = selected.size !== saved.size || [...selected].some((id) => !saved.has(id));

  return (
    <>
      <div className="section">
        <h2>Kontingent</h2>
        {limits ? (
          <p>
            {limits.max_cpu_cores} CPU-Kerne · {(limits.max_ram_mb / 1024).toFixed(1)} GB RAM · {limits.max_containers} Server —{' '}
            <span style={{ color: 'var(--txt-mut)' }}>zusammengezählt über alle Regionen.</span>
          </p>
        ) : (
          <p>Lade…</p>
        )}
        <p style={{ color: 'var(--txt-mut)', fontSize: 13 }}>
          Ändern unter <Link to="/admin/orgs">Organisationen</Link> → Bearbeiten.
        </p>
      </div>

      <div className="section">
        <h2>Erlaubte Regionen</h2>
        <p style={{ color: 'var(--txt-mut)', fontSize: 13 }}>
          Nur in diesen Regionen kann die Organisation Server anlegen oder dorthin umziehen. Ein Entzug betrifft keine
          bestehenden Server — sie laufen weiter.
        </p>
        {regions.map((region) => (
          <label key={region.id} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '6px 0', cursor: 'pointer' }}>
            <input type="checkbox" checked={selected.has(region.id)} onChange={() => toggle(region.id)} />
            <span>
              {region.name} <code style={{ fontSize: 12 }}>{region.slug}</code>
              {!region.enabled && <span style={{ marginLeft: 6, fontSize: 12, color: 'var(--err)' }}>deaktiviert</span>}
              <span style={{ marginLeft: 6, fontSize: 12, color: 'var(--txt-mut)' }}>
                {region.nodes.length} {region.nodes.length === 1 ? 'Node' : 'Nodes'}
              </span>
            </span>
          </label>
        ))}
        {selected.size === 0 && regions.length > 0 && (
          <p style={{ color: 'var(--err)', fontSize: 13 }}>Ohne Region kann diese Organisation keine neuen Server anlegen.</p>
        )}
        <div style={{ marginTop: 12 }}>
          <button className="btn btn-primary btn-sm" onClick={save} disabled={!dirty || saving}>Speichern</button>
        </div>
      </div>
    </>
  );
}
