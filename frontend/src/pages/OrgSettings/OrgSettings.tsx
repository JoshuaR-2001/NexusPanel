import { useEffect, useState } from 'react';
import { Save, UserPlus, Trash2, Users } from 'lucide-react';
import { api, showToast } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { Organization, Member, OrgRole, OrgRegion } from '../../types';
import Modal from '../../components/Modal/Modal';
import DiscordSection from './DiscordSection';
import './OrgSettings.css';

export default function OrgSettings() {
  const { currentOrg } = useOrg();
  // Regionen, die diese Organisation nutzen darf (legt der Betreiber fest).
  const [orgRegions, setOrgRegions] = useState<OrgRegion[]>([]);
  useEffect(() => {
    if (!currentOrg) return;
    api.get<OrgRegion[]>(`/api/orgs/${currentOrg.id}/regions`, { silent: true })
      .then((list) => setOrgRegions(Array.isArray(list) ? list : []))
      .catch(() => setOrgRegions([]));
  }, [currentOrg?.id]);
  const [org, setOrg] = useState<Organization | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [roles, setRoles] = useState<OrgRole[]>([]);
  const [name, setName] = useState('');
  const [maxCpu, setMaxCpu] = useState(4);
  const [maxRam, setMaxRam] = useState(8192);
  const [maxContainers, setMaxContainers] = useState(5);
  const [saved, setSaved] = useState(false);

  // Benutzerrolle (fuer Limit-Berechtigung)
  const [userGlobalRole, setUserGlobalRole] = useState('user');
  const [userId, setUserId] = useState<number | null>(null);

  // Einladen-Modal
  const [showInvite, setShowInvite] = useState(false);
  const [inviteUsername, setInviteUsername] = useState('');
  const [inviteRole, setInviteRole] = useState('member');
  const [inviting, setInviting] = useState(false);

  // Rolle zuweisen Modal
  const [showRoleModal, setShowRoleModal] = useState(false);
  const [selectedMember, setSelectedMember] = useState<Member | null>(null);
  const [selectedRoleId, setSelectedRoleId] = useState<number | null>(null);

  useEffect(() => {
    if (!currentOrg) return;
    setOrg(currentOrg);
    setName(currentOrg.name);
    setMaxCpu(currentOrg.max_cpu_cores);
    setMaxRam(currentOrg.max_ram_mb);
    setMaxContainers(currentOrg.max_containers);
    loadMembers();
    loadRoles();
    // Ein Profilabruf je Org-Wechsel; die eigene Mitgliedschaft folgt unten aus der Mitgliederliste.
    api.get<{ id: number; global_role: string }>('/api/profile').then((p) => {
      setUserGlobalRole(p.global_role);
      setUserId(p.id);
    }).catch(() => {});
  }, [currentOrg?.id]);

  async function loadMembers() {
    if (!currentOrg) return;
    try {
      const data = await api.get<Member[]>(`/api/orgs/${currentOrg.id}/members`);
      setMembers(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error('Failed to load members:', err);
    }
  }

  async function loadRoles() {
    if (!currentOrg) return;
    try {
      const data = await api.get<OrgRole[]>(`/api/orgs/${currentOrg.id}/roles`);
      setRoles(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error('Failed to load roles:', err);
    }
  }

  const userMembership = members.find((m) => m.user_id === userId);
  const canEditLimits = userGlobalRole === 'super_admin' || userGlobalRole === 'super_mod';
  // Super-Admins können immer Mitglieder verwalten, sonst nur Owner/Admin
  const canManageMembers = userGlobalRole === 'super_admin' || userGlobalRole === 'super_mod'
    || userMembership?.is_owner || userMembership?.role === 'owner' || userMembership?.role === 'admin';

  async function saveSettings() {
    if (!org) return;
    try {
      const payload: Record<string, unknown> = { name };
      if (canEditLimits) {
        payload.max_cpu_cores = maxCpu;
        payload.max_ram_mb = maxRam;
        payload.max_containers = maxContainers;
      }
      const updated = await api.put<Organization>(`/api/orgs/${org.id}`, payload);
      setOrg(updated);
      setSaved(true);
      showToast('Einstellungen gespeichert', 'success');
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      console.error('Failed to save settings:', err);
    }
  }

  function openInvite() {
    setInviteUsername('');
    setInviteRole('member');
    setShowInvite(true);
  }

  async function inviteUser() {
    if (!inviteUsername.trim() || !org) return;
    setInviting(true);
    try {
      await api.post(`/api/orgs/${org.id}/members`, {
        username: inviteUsername.trim(),
        role: inviteRole,
      });
      showToast('Benutzer eingeladen', 'success');
      setShowInvite(false);
      loadMembers();
    } catch (err) {
      console.error('Failed to invite user:', err);
    } finally {
      setInviting(false);
    }
  }

  async function removeMember(member: Member) {
    if (!confirm(`Mitglied #${member.user_id} wirklich entfernen?`)) return;
    try {
      await api.delete(`/api/orgs/${org!.id}/members/${member.id}`);
      setMembers(members.filter((m) => m.id !== member.id));
      showToast('Mitglied entfernt', 'success');
    } catch (err) {
      console.error('Failed to remove member:', err);
    }
  }

  function openRoleModal(member: Member) {
    setSelectedMember(member);
    setSelectedRoleId(member.role_id);
    setShowRoleModal(true);
  }

  function toggleOwnerStatus() {
    if (!selectedMember) return;
    setSelectedMember({ ...selectedMember, is_owner: !selectedMember.is_owner });
  }

  async function assignRole() {
    if (!selectedMember || !org) return;
    try {
      await api.put(`/api/orgs/${org.id}/members/${selectedMember.id}/role`, {
        role_id: selectedRoleId,
        is_owner: selectedMember.is_owner,
      });
      showToast('Rolle zugewiesen', 'success');
      setShowRoleModal(false);
      loadMembers();
    } catch (err) {
      console.error('Failed to assign role:', err);
    }
  }

  function getRoleName(roleId: number | null) {
    if (!roleId) return 'Keine Rolle';
    const role = roles.find((r) => r.id === roleId);
    return role ? role.name : 'Unbekannt';
  }

  function getRoleColor(roleId: number | null) {
    if (!roleId) return '#666';
    const role = roles.find((r) => r.id === roleId);
    return role?.color || '#666';
  }

  if (!org) return <div className="empty-state"><p>Keine Organisation gefunden.</p></div>;

  return (
    <div style={{ maxWidth: 800 }}>
      <div className="page-header">
        <div>
          <h1>Einstellungen</h1>
          <p>Organisation: {org.name}</p>
        </div>
      </div>

      <div className="settings-section">
        <h2>Allgemein</h2>
        <div className="form-group">
          <label>Organisationsname</label>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </div>
      </div>

      <div className="settings-section">
        <h2>Ressourcen-Limits</h2>
        {!canEditLimits && (
          <p style={{ fontSize: 12, color: 'var(--txt)', marginBottom: 12, fontStyle: 'italic' }}>
            Nur Super Admin oder Super Mod darf Limits anpassen.
          </p>
        )}
        <div className="settings-grid">
          <div className="form-group">
            <label style={{ opacity: canEditLimits ? 1 : 0.5 }}>Max. CPU-Kerne</label>
            <input
              type="number"
              value={maxCpu}
              onChange={(e) => setMaxCpu(Number(e.target.value))}
              disabled={!canEditLimits}
              style={!canEditLimits ? { opacity: 0.5, cursor: 'not-allowed' } : undefined}
            />
          </div>
          <div className="form-group">
            <label style={{ opacity: canEditLimits ? 1 : 0.5 }}>Max. RAM (MB)</label>
            <input
              type="number"
              value={maxRam}
              onChange={(e) => setMaxRam(Number(e.target.value))}
              disabled={!canEditLimits}
              style={!canEditLimits ? { opacity: 0.5, cursor: 'not-allowed' } : undefined}
            />
          </div>
          <div className="form-group">
            <label style={{ opacity: canEditLimits ? 1 : 0.5 }}>Max. Container</label>
            <input
              type="number"
              value={maxContainers}
              onChange={(e) => setMaxContainers(Number(e.target.value))}
              disabled={!canEditLimits}
              style={!canEditLimits ? { opacity: 0.5, cursor: 'not-allowed' } : undefined}
            />
          </div>
        </div>
        <p style={{ fontSize: 13, color: 'var(--txt-mut)', margin: '4px 0 0' }}>
          Die Limits gelten über alle Regionen zusammen.{' '}
          {orgRegions.length > 0
            ? <>Nutzbare {orgRegions.length === 1 ? 'Region' : 'Regionen'}: <strong style={{ color: 'var(--txt)' }}>{orgRegions.map((r) => r.name).join(', ')}</strong>.</>
            : 'Für diese Organisation ist derzeit keine Region freigegeben — neue Server sind nicht möglich.'}
          {' '}Welche Regionen freigegeben sind, legt der Betreiber fest.
        </p>
      </div>

      <button className="btn btn-primary" onClick={saveSettings} style={{ marginTop: 16, marginBottom: 24 }}>
        <Save size={14} /> {saved ? 'Gespeichert!' : 'Speichern'}
      </button>

      <div className="settings-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2>Mitglieder</h2>
          {canManageMembers && (
            <button className="btn btn-secondary btn-sm" onClick={openInvite}><UserPlus size={14} /> Einladen</button>
          )}
        </div>
        <table className="player-table">
          <thead>
            <tr>
              <th>Benutzer</th>
              <th>Rolle</th>
              <th>Status</th>
              <th>Beigetreten</th>
              <th>Aktionen</th>
            </tr>
          </thead>
          <tbody>
            {members.map((m) => (
              <tr key={m.id}>
                <td>{m.username || `User #${m.user_id}`}</td>
                <td>
                  <span
                    className="role-badge"
                    style={{
                      backgroundColor: getRoleColor(m.role_id),
                      color: '#fff',
                      padding: '2px 8px',
                      borderRadius: '12px',
                      fontSize: '11px',
                    }}
                  >
                    {getRoleName(m.role_id)}
                  </span>
                </td>
                <td>
                  {m.is_owner && <span className="badge badge-owner">👑 Owner</span>}
                </td>
                <td>{new Date(m.joined_at).toLocaleDateString('de-DE')}</td>
                <td>
                  <div style={{ display: 'flex', gap: '4px' }}>
                    {canManageMembers && (
                      <>
                        <button
                          className="icon-btn"
                          title="Rolle zuweisen"
                          onClick={() => openRoleModal(m)}
                        >
                          <Users size={14} />
                        </button>
                        {m.role !== 'owner' && !m.is_owner && (
                          <button
                            className="icon-btn"
                            title="Entfernen"
                            onClick={() => removeMember(m)}
                          >
                            <Trash2 size={14} />
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Discord-Anbindung: Bot einladen, Discord-Rollen auf Org-Rollen mappen */}
      {org && <DiscordSection orgId={org.id} roles={roles} />}

      {/* Einladen-Modal */}
      <Modal title="Benutzer einladen" open={showInvite} onClose={() => setShowInvite(false)}>
        <div className="form-group">
          <label>Benutzername</label>
          <input
            value={inviteUsername}
            onChange={(e) => setInviteUsername(e.target.value)}
            placeholder="Benutzername eingeben"
            onKeyDown={(e) => e.key === 'Enter' && inviteUser()}
          />
        </div>
        <div className="form-group">
          <label>Standard-Rolle</label>
          <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
            <option value="member">Member</option>
            <option value="admin">Admin</option>
          </select>
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowInvite(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={inviteUser} disabled={!inviteUsername.trim() || inviting}>
            {inviting ? 'Einladen...' : 'Einladen'}
          </button>
        </div>
      </Modal>

      {/* Rolle zuweisen Modal */}
      <Modal title="Rolle zuweisen" open={showRoleModal} onClose={() => setShowRoleModal(false)}>
        <div className="form-group">
          <label>Mitglied</label>
          <p style={{ fontSize: 14, color: 'var(--txt)' }}>
            {selectedMember?.username || `User #${selectedMember?.user_id}`}
          </p>
        </div>
        <div className="form-group">
          <label>Rolle</label>
          <select value={selectedRoleId || ''} onChange={(e) => setSelectedRoleId(Number(e.target.value) || null)}>
            <option value="">-- Keine Rolle --</option>
            {roles.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label style={{ display: 'flex', alignItems: 'center', gap: '8px', cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={selectedMember?.is_owner || false}
              onChange={toggleOwnerStatus}
              style={{ width: 'auto', margin: 0 }}
            />
            <span>👑 Ist Owner</span>
          </label>
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowRoleModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={assignRole}>Speichern</button>
        </div>
      </Modal>
    </div>
  );
}
