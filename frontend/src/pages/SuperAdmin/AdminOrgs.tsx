import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Plus, Pencil, Trash2, Settings, UserCircle } from 'lucide-react';
import { api } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { User, Organization } from '../../types';
import Modal from '../../components/Modal/Modal';
import type { AdminRegion } from './AdminNodes';

export default function AdminOrgs() {
  const { reload: reloadOrgs } = useOrg();
  const [users, setUsers] = useState<User[]>([]);
  const [orgs, setOrgs] = useState<Organization[]>([]);
  const [orgOwners, setOrgOwners] = useState<Record<number, string>>({});
  const [orgMembers, setOrgMembers] = useState<Record<number, number[]>>({}); // orgId -> [userIds]
  const [showModal, setShowModal] = useState(false);
  const [showBillingModal, setShowBillingModal] = useState(false);
  const [showOwnerModal, setShowOwnerModal] = useState(false);
  const [editing, setEditing] = useState<Organization | null>(null);
  const [billingOrg, setBillingOrg] = useState<Organization | null>(null);
  const [ownerOrg, setOwnerOrg] = useState<Organization | null>(null);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [cpu, setCpu] = useState(4);
  const [ram, setRam] = useState(8192);
  const [containers, setContainers] = useState(5);
  // Backup-Kontingent je Container in GB, 0 = unbegrenzt
  const [backupGb, setBackupGb] = useState(20);
  // Billing-Bereich fuer diese Org sichtbar (Sidebar /billing + Admin-Tab).
  // Default an = Bestandsverhalten.
  const [billingEnabled, setBillingEnabled] = useState(true);
  const [ownerId, setOwnerId] = useState(0);
  const [newOwnerId, setNewOwnerId] = useState(0);
  const [error, setError] = useState('');
  // Multi-Node: alle Regionen (mit den Orgs, die sie nutzen dürfen) und die
  // Auswahl im Bearbeiten-Dialog.
  const [regions, setRegions] = useState<AdminRegion[]>([]);
  const [regionIds, setRegionIds] = useState<Set<number>>(new Set());

  async function loadRegions() {
    try {
      const res = await api.get<{ regions: AdminRegion[] }>('/api/admin/regions', { silent: true });
      setRegions(res.regions);
      return res.regions;
    } catch {
      return [];
    }
  }

  function toggleRegion(id: number) {
    setRegionIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  // Billing settings state
  const [billingPriceRam, setBillingPriceRam] = useState<number | ''>('');
  const [billingPriceCpu, setBillingPriceCpu] = useState<number | ''>('');
  const [billingPriceContainer, setBillingPriceContainer] = useState<number | ''>('');
  const [billingMinPrice, setBillingMinPrice] = useState<number | ''>('');
  const [billingMaxPrice, setBillingMaxPrice] = useState<number | ''>('');
  const [billingDiscount, setBillingDiscount] = useState(0);

  useEffect(() => { loadData(); loadRegions(); }, []);

  async function loadData() {
    // Mitglieder aller Orgs in einer Abfrage statt /api/orgs/{id}/members je Org.
    const [userList, orgList, members] = await Promise.all([
      api.get<User[]>('/api/users').then((data) => Array.isArray(data) ? data : []),
      api.get<Organization[]>('/api/orgs').then((data) => Array.isArray(data) ? data : []),
      api.get<{ org_id: number; user_id: number; is_owner: boolean }[]>('/api/admin/org-members').catch(() => []),
    ]);
    setUsers(userList);
    setOrgs(orgList);

    const owners: Record<number, string> = {};
    const membersByOrg: Record<number, number[]> = {};
    for (const m of members) {
      (membersByOrg[m.org_id] ??= []).push(m.user_id);
      if (m.is_owner && !(m.org_id in owners)) {
        const u = userList.find((u) => u.id === m.user_id);
        owners[m.org_id] = u?.username ?? `User #${m.user_id}`;
      }
    }
    setOrgOwners(owners);
    setOrgMembers(membersByOrg);
  }

  function openCreate() {
    setEditing(null);
    setName(''); setSlug(''); setCpu(4); setRam(8192); setContainers(5); setBackupGb(20); setOwnerId(0); setBillingEnabled(true);
    setRegionIds(new Set(regions.filter((r) => r.is_default).map((r) => r.id)));
    setError('');
    setShowModal(true);
  }

  function openEdit(org: Organization) {
    setEditing(org);
    setName(org.name); setSlug(org.slug); setCpu(org.max_cpu_cores);
    setRam(org.max_ram_mb); setContainers(org.max_containers);
    setBackupGb(org.max_backup_gb_per_container ?? 20);
    setBillingEnabled(org.billing_enabled ?? true);
    setRegionIds(new Set(regions.filter((r) => (r.org_ids ?? []).includes(org.id)).map((r) => r.id)));
    setError('');
    setShowModal(true);
  }

  async function openBillingSettings(org: Organization) {
    setBillingOrg(org);
    try {
      const [billing, globalSettings] = await Promise.all([
        api.get<any>(`/api/orgs/${org.id}/billing/settings`),
        api.get<any>('/api/admin/billing/settings'),
      ]);

      // Wenn org-spezifische Preise nicht gesetzt sind, nutze globale
      setBillingPriceRam(billing.price_per_ram_gb ?? '');
      setBillingPriceCpu(billing.price_per_cpu_core ?? '');
      setBillingPriceContainer(billing.price_per_container ?? '');
      setBillingMinPrice(billing.min_price_per_day ?? '');
      setBillingMaxPrice(billing.max_price_per_day ?? '');
      setBillingDiscount(billing.discount_percent ?? globalSettings.global_discount_percent ?? 0);
      setShowBillingModal(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Fehler beim Laden der Billing-Einstellungen');
    }
  }

  async function saveBillingSettings() {
    if (!billingOrg) return;
    setError('');

    try {
      await api.put(`/api/orgs/${billingOrg.id}/billing/settings`, {
        price_per_ram_gb: billingPriceRam === '' ? null : Number(billingPriceRam),
        price_per_cpu_core: billingPriceCpu === '' ? null : Number(billingPriceCpu),
        price_per_container: billingPriceContainer === '' ? null : Number(billingPriceContainer),
        min_price_per_day: billingMinPrice === '' ? null : Number(billingMinPrice),
        max_price_per_day: billingMaxPrice === '' ? null : Number(billingMaxPrice),
        discount_percent: billingDiscount,
      });

      setShowBillingModal(false);
      setBillingOrg(null);
      setBillingPriceRam('');
      setBillingPriceCpu('');
      setBillingPriceContainer('');
      setBillingMinPrice('');
      setBillingMaxPrice('');
      setBillingDiscount(0);
    } catch (err) {
      setError((err as Error).message || 'Fehler beim Speichern');
    }
  }

  function calculatePreview() {
    const ramPrice = billingPriceRam === '' ? 0.025 : Number(billingPriceRam);
    const cpuPrice = billingPriceCpu === '' ? 0.025 : Number(billingPriceCpu);
    const containerPrice = billingPriceContainer === '' ? 0.10 : Number(billingPriceContainer);

    // Beispiel: 4GB RAM, 2 CPU, 3 Container pro Tag
    const subtotal = (4 * ramPrice + 2 * cpuPrice + 3 * containerPrice);
    const min = billingMinPrice === '' ? 0.50 : Number(billingMinPrice);
    const max = billingMaxPrice === '' ? 20.00 : Number(billingMaxPrice);
    const limitedSubtotal = Math.max(Math.min(subtotal, max), min);
    const discountAmount = limitedSubtotal * (billingDiscount / 100);

    return {
      subtotal: limitedSubtotal,
      discount: discountAmount,
      total: limitedSubtotal - discountAmount,
    };
  }

  const preview = billingOrg ? calculatePreview() : null;

  async function save() {
    setError('');
    try {
      if (editing) {
        const updated = await api.put<Organization>(`/api/orgs/${editing.id}`, {
          name, max_cpu_cores: cpu, max_ram_mb: ram, max_containers: containers,
          max_backup_gb_per_container: backupGb, billing_enabled: billingEnabled,
        });
        setOrgs(orgs.map((o) => (o.id === editing.id ? updated : o)));
        await api.put(`/api/admin/orgs/${editing.id}/regions`, { region_ids: [...regionIds] });
        loadRegions();
        reloadOrgs();
      } else {
        const created = await api.post<Organization>('/api/orgs', {
          name, slug, max_cpu_cores: cpu, max_ram_mb: ram,
          max_containers: containers, max_backup_gb_per_container: backupGb,
          billing_enabled: billingEnabled,
          ...(ownerId ? { owner_id: ownerId } : {}),
        });
        await api.put(`/api/admin/orgs/${created.id}/regions`, { region_ids: [...regionIds] });
        loadData(); loadRegions(); reloadOrgs();
      }
      setShowModal(false);
    } catch (err) { setError(err instanceof Error ? err.message : 'Fehler'); }
  }

  async function deleteOrg(org: Organization) {
    if (!confirm(`Organisation "${org.name}" wirklich löschen?`)) return;
    try {
      await api.delete(`/api/orgs/${org.id}`);
      setOrgs(orgs.filter((o) => o.id !== org.id));
      reloadOrgs();
    } catch { /* */ }
  }

  function openChangeOwner(org: Organization) {
    setOwnerOrg(org);
    setNewOwnerId(0);
    setShowOwnerModal(true);
  }

  // Hilfsfunktion: Prüft ob User bereits Mitglied der Org ist
  function isMemberOfOrg(userId: number, orgId: number): boolean {
    return (orgMembers[orgId] || []).includes(userId);
  }

  async function saveChangeOwner() {
    if (!ownerOrg || !newOwnerId) return;
    setError('');

    try {
      // Transfer ownership Endpoint aufrufen
      await api.put(`/api/orgs/${ownerOrg.id}/owner`, {
        new_owner_user_id: newOwnerId,
        new_role_id: null, // Alter Owner behält seine aktuelle Rolle
      });

      setShowOwnerModal(false);
      setOwnerOrg(null);
      loadData();
      reloadOrgs();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Fehler beim Ändern des Owners');
    }
  }

  return (
    <>
      <div className="section">
        <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ fontSize: 15, margin: 0 }}>Alle Organisationen</h2>
          <button className="btn btn-primary btn-sm" onClick={openCreate}><Plus size={14} /> Organisation erstellen</button>
        </div>
        <table className="player-table">
          <thead>
            <tr><th>ID</th><th>Name</th><th>Owner</th><th>Kontingent</th><th>Regionen</th><th title="Backup-Kontingent je Container">Backup</th><th>Billing</th><th>Erstellt</th><th>Aktionen</th></tr>
          </thead>
          <tbody>
            {orgs.length === 0 ? (
              <tr><td colSpan={9} style={{ textAlign: 'center', padding: 40, color: 'var(--txt)' }}>Noch keine Organisationen.</td></tr>
            ) : orgs.map((org) => (
              <tr key={org.id}>
                <td>{org.id}</td>
                <td style={{ fontWeight: 500 }}>
                  <Link to={`/admin/orgs/${org.id}`} style={{ color: 'var(--acc, var(--acc))', textDecoration: 'none' }}>
                    {org.name}
                  </Link>
                  <div><code style={{ fontSize: 11 }}>{org.slug}</code></div>
                </td>
                <td>{orgOwners[org.id] ?? '—'}</td>
                <td title="Gilt über alle Regionen zusammen">
                  {org.max_cpu_cores} Kerne · {(org.max_ram_mb / 1024).toFixed(1)} GB<br />{org.max_containers} Server
                </td>
                <td>
                  {regions.filter((r) => (r.org_ids ?? []).includes(org.id)).map((r) => r.name).join(', ')
                    || <span style={{ color: 'var(--err)' }}>keine</span>}
                </td>
                <td>{org.max_backup_gb_per_container > 0 ? `${org.max_backup_gb_per_container} GB` : 'unbegrenzt'}</td>
                <td>
                  {org.billing_enabled === false ? (
                    <span style={{ color: 'var(--txt-mut)' }}>aus</span>
                  ) : (
                    <span style={{ color: 'var(--ok, var(--txt))' }}>an</span>
                  )}
                </td>
                <td>{new Date(org.created_at).toLocaleDateString('de-DE')}</td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button className="icon-btn" title="Owner ändern" onClick={() => openChangeOwner(org)}><UserCircle size={14} /></button>
                    <button className="icon-btn" title="Bearbeiten" onClick={() => openEdit(org)}><Pencil size={14} /></button>
                    {/* Bei deaktiviertem Billing würden die Endpunkte mit
                        403 BILLING_DISABLED antworten — Knopf deshalb sperren
                        statt ins Leere laufen zu lassen. Wieder einschalten
                        geht über „Bearbeiten" links daneben. */}
                    <button
                      className="icon-btn"
                      title={org.billing_enabled === false
                        ? 'Billing ist für diese Organisation deaktiviert'
                        : 'Billing Einstellungen'}
                      onClick={() => openBillingSettings(org)}
                      disabled={org.billing_enabled === false}
                      style={org.billing_enabled === false ? { opacity: 0.4, cursor: 'not-allowed' } : undefined}
                    ><Settings size={14} /></button>
                    <button className="icon-btn" title="Löschen" onClick={() => deleteOrg(org)}><Trash2 size={14} /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal title={editing ? `Organisation bearbeiten — ${editing.name}` : 'Organisation erstellen'} open={showModal} onClose={() => setShowModal(false)}>
        {error && <div className="login-error">{error}</div>}
        <div className="form-group"><label style={{ color: 'var(--txt)' }}>Name</label><input value={name} onChange={(e) => { setName(e.target.value); if (!editing) setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '-')); }} placeholder="Meine Organisation" style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} /></div>
        {!editing && <div className="form-group"><label style={{ color: 'var(--txt)' }}>Slug</label><input value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="meine-org" style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} /></div>}
        <div className="form-group"><label style={{ color: 'var(--txt)' }}>Max. CPU-Kerne</label><input type="number" value={cpu} onChange={(e) => setCpu(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} /></div>
        <div className="form-group"><label style={{ color: 'var(--txt)' }}>Max. RAM (MB)</label><input type="number" value={ram} onChange={(e) => setRam(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} /></div>
        <div className="form-group"><label style={{ color: 'var(--txt)' }}>Max. Container</label><input type="number" value={containers} onChange={(e) => setContainers(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} /></div>
        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>Backup-Kontingent pro Container (GB)</label>
          <input type="number" min={0} value={backupGb} onChange={(e) => setBackupGb(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
          <small style={{ color: 'var(--txt-mut)' }}>
            Gilt je Server: Summe seiner Backups. Wird das Kontingent überschritten,
            werden die ältesten Backups automatisch entfernt. 0 = unbegrenzt.
          </small>
        </div>
        {regions.length > 0 && (
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Erlaubte Regionen</label>
            {regions.map((r) => (
              <label key={r.id} style={{ color: 'var(--txt)', display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', fontWeight: 400, padding: '3px 0' }}>
                <input type="checkbox" checked={regionIds.has(r.id)} onChange={() => toggleRegion(r.id)} style={{ width: 'auto', margin: 0, cursor: 'pointer' }} />
                {r.name}
                {!r.enabled && <span style={{ fontSize: 12, color: 'var(--err)' }}>deaktiviert</span>}
              </label>
            ))}
            <small style={{ color: 'var(--txt-mut)' }}>
              Wo die Organisation Server anlegen und wohin sie umziehen darf. Die Limits oben gelten über alle
              Regionen zusammen. Ein Entzug betrifft keine bestehenden Server.
            </small>
          </div>
        )}
        <div className="form-group">
          <label style={{ color: 'var(--txt)', display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={billingEnabled}
              onChange={(e) => setBillingEnabled(e.target.checked)}
              style={{ width: 'auto', margin: 0, cursor: 'pointer' }}
            />
            Billing für diese Organisation aktiviert
          </label>
          <small style={{ color: 'var(--txt-mut)' }}>
            Aus: die Org sieht den Bereich „Billing" nicht, und der Billing-Tab im
            Org-Detail wird ausgeblendet. Nutzungsdaten werden weiterhin erfasst
            und Rechnungen weiterhin erzeugt — es ist ein Sichtbarkeitsschalter,
            keine Abrechnungspause.
          </small>
        </div>
        {!editing && (
          <div className="form-group"><label style={{ color: 'var(--txt)' }}>Owner (Besitzer)</label>
            <select value={ownerId} onChange={(e) => setOwnerId(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }}>
              <option value={0}>— Ich selbst (Standard) —</option>
              {users.filter((u) => u.is_active).map((u) => <option key={u.id} value={u.id}>{u.username} ({u.email})</option>)}
            </select>
          </div>
        )}
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={save}>{editing ? 'Speichern' : 'Erstellen'}</button>
        </div>
      </Modal>

      {/* Owner Change Modal */}
      <Modal title={`Owner ändern — ${ownerOrg?.name}`} open={showOwnerModal} onClose={() => setShowOwnerModal(false)}>
        {error && <div className="login-error">{error}</div>}

        <div style={{ background: 'var(--surface)', padding: 12, borderRadius: 6, marginBottom: 16, fontSize: 13, border: '1px solid var(--line)' }}>
          <strong>Aktueller Owner:</strong> {orgOwners[ownerOrg?.id ?? -1] ?? 'Unbekannt'}
        </div>

        <div style={{ background: 'var(--surface)', padding: 12, borderRadius: 6, marginBottom: 16, fontSize: 12, border: '1px solid var(--line)' }}>
          <strong>Hinweis:</strong> Als Super Admin kannst du jeden Benutzer als Owner setzen.
          Benutzer die noch nicht Mitglied sind, werden automatisch zur Organisation hinzugefügt.
        </div>

        <div className="form-group">
          <label style={{ color: 'var(--txt)' }}>Neuer Owner</label>
          <select value={newOwnerId} onChange={(e) => setNewOwnerId(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }}>
            <option value={0}>— Benutzer auswählen —</option>
            {users.filter((u) => u.is_active).map((u) => {
              const isMember = isMemberOfOrg(u.id, ownerOrg?.id ?? -1);
              const isCurrentOwner = orgOwners[ownerOrg?.id ?? -1] === u.username;
              return (
                <option key={u.id} value={u.id} disabled={isCurrentOwner}>
                  {u.username} ({u.email}){isMember ? ' ✓ Mitglied' : ' (wird hinzugefügt)'}{isCurrentOwner ? ' (aktueller Owner)' : ''}
                </option>
              );
            })}
          </select>
        </div>

        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowOwnerModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveChangeOwner}>Owner ändern</button>
        </div>
      </Modal>

      {/* Billing Settings Modal */}
      <Modal title={billingOrg ? `Billing Einstellungen — ${billingOrg.name}` : 'Billing'} open={showBillingModal} onClose={() => setShowBillingModal(false)}>
        {error && <div className="login-error">{error}</div>}

        <div style={{ background: 'var(--surface)', padding: 12, borderRadius: 6, marginBottom: 16, fontSize: 12, border: '1px solid var(--line)' }}>
          <strong>Preisbeispiel (1 Tag):</strong> 4GB RAM, 2 CPU Kerne, 3 Container
          {preview && (
            <div style={{ marginTop: 8, display: 'flex', justifyContent: 'space-between' }}>
              <span>Subtotal:</span>
              <span>{preview.subtotal.toFixed(2)}€</span>
            </div>
          )}
          {preview && (
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span>Rabatt ({billingDiscount}%):</span>
              <span style={{ color: '#22c55e' }}>-{preview.discount.toFixed(2)}€</span>
            </div>
          )}
          {preview && (
            <div style={{ display: 'flex', justifyContent: 'space-between', borderTop: '1px solid var(--line)', marginTop: 8, paddingTop: 8 }}>
              <strong>Total:</strong>
              <strong style={{ color: 'var(--acc)' }}>{preview.total.toFixed(2)}€</strong>
            </div>
          )}
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 12 }}>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>RAM Preis (pro GB/Tag)</label>
            <input type="number" step="0.001" value={billingPriceRam} onChange={(e) => setBillingPriceRam(e.target.value === '' ? '' : Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
            <div className="hint" style={{ fontSize: 11, color: 'var(--txt-mut)' }}>leer = globale Einstellung</div>
          </div>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>CPU Preis (pro Kern/Tag)</label>
            <input type="number" step="0.001" value={billingPriceCpu} onChange={(e) => setBillingPriceCpu(e.target.value === '' ? '' : Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
            <div className="hint" style={{ fontSize: 11, color: 'var(--txt-mut)' }}>leer = globale Einstellung</div>
          </div>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Container Preis (pro Tag)</label>
            <input type="number" step="0.01" value={billingPriceContainer} onChange={(e) => setBillingPriceContainer(e.target.value === '' ? '' : Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
            <div className="hint" style={{ fontSize: 11, color: 'var(--txt-mut)' }}>leer = globale Einstellung</div>
          </div>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Rabatt (in %)</label>
            <input type="number" step="1" min="0" max="100" value={billingDiscount} onChange={(e) => setBillingDiscount(Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
          </div>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Mindestpreis (pro Tag)</label>
            <input type="number" step="0.10" value={billingMinPrice} onChange={(e) => setBillingMinPrice(e.target.value === '' ? '' : Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
            <div className="hint" style={{ fontSize: 11, color: 'var(--txt-mut)' }}>leer = globale Einstellung</div>
          </div>
          <div className="form-group">
            <label style={{ color: 'var(--txt)' }}>Maximalpreis (pro Tag)</label>
            <input type="number" step="1.00" value={billingMaxPrice} onChange={(e) => setBillingMaxPrice(e.target.value === '' ? '' : Number(e.target.value))} style={{ background: 'var(--surface)', border: '1px solid var(--line)', color: 'var(--txt)' }} />
            <div className="hint" style={{ fontSize: 11, color: 'var(--txt-mut)' }}>leer = globale Einstellung</div>
          </div>
        </div>

        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowBillingModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveBillingSettings}>Speichern</button>
        </div>
      </Modal>
    </>
  );
}
