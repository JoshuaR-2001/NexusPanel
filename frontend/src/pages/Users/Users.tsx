import { useEffect, useState } from 'react';
import { Users as UsersIcon, UserPlus, Trash2, Shield, Edit } from 'lucide-react';
import { api, showToast } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import Modal from '../../components/Modal/Modal';

interface MemberWithUser {
  id: number;
  user_id: number;
  org_id: number;
  role: string;
  role_id: number | null;
  is_owner: boolean;
  joined_at: string;
  username?: string;
  email?: string;
}

interface OrgRole {
  id: number;
  name: string;
  description: string | null;
  color: string | null;
  is_custom: boolean;
}

export default function UsersPage() {
  const { currentOrg } = useOrg();
  const [members, setMembers] = useState<MemberWithUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [roles, setRoles] = useState<OrgRole[]>([]);
  const [userGlobalRole, setUserGlobalRole] = useState('user');

  // Einladen-Modal
  const [showInvite, setShowInvite] = useState(false);
  const [inviteUsername, setInviteUsername] = useState('');
  const [inviteRole, setInviteRole] = useState('member');
  const [inviting, setInviting] = useState(false);

  // Rollen-Editier-Modal
  const [showRoleModal, setShowRoleModal] = useState(false);
  const [selectedMember, setSelectedMember] = useState<MemberWithUser | null>(null);
  const [selectedRoleId, setSelectedRoleId] = useState<number | null>(null);

  const orgId = currentOrg?.id ?? 0;

  useEffect(() => {
    if (!orgId) { setLoading(false); return; }
    loadMembers();
    loadRoles();
    api.get<{ global_role: string }>('/api/profile').then((p) => setUserGlobalRole(p.global_role)).catch(() => {});
  }, [orgId]);

  async function loadMembers() {
    setLoading(true);
    try {
      const memberList = await api.get<MemberWithUser[]>(`/api/orgs/${orgId}/members`);
      setMembers(Array.isArray(memberList) ? memberList : []);
    } catch {
      setMembers([]);
    } finally {
      setLoading(false);
    }
  }

  async function loadRoles() {
    try {
      const rolesData = await api.get<OrgRole[]>(`/api/orgs/${orgId}/roles`);
      setRoles(Array.isArray(rolesData) ? rolesData : []);
    } catch {
      setRoles([]);
    }
  }

  function openInvite() {
    setInviteUsername('');
    setInviteRole('member');
    setShowInvite(true);
  }

  async function inviteUser() {
    if (!inviteUsername.trim()) return;
    setInviting(true);
    try {
      await api.post(`/api/orgs/${orgId}/members`, {
        username: inviteUsername.trim(),
        role: inviteRole,
      });
      // Das Backend verrät nicht, ob es das Konto gibt (Nutzerliste nicht abgreifbar).
      showToast('Einladung angelegt, falls das Konto existiert', 'success');
      setShowInvite(false);
      loadMembers();
    } catch {
      // Toast wird vom API-Client angezeigt
    } finally {
      setInviting(false);
    }
  }

  async function removeMember(member: MemberWithUser) {
    const name = member.username || `User #${member.user_id}`;
    if (!confirm(`"${name}" wirklich aus der Organisation entfernen?`)) return;
    try {
      await api.delete(`/api/orgs/${orgId}/members/${member.id}`);
      showToast(`${name} entfernt`, 'success');
      setMembers(members.filter((m) => m.id !== member.id));
    } catch {
      // Toast wird vom API-Client angezeigt
    }
  }

  function openRoleModal(member: MemberWithUser) {
    setSelectedMember(member);
    setSelectedRoleId(member.role_id);
    setShowRoleModal(true);
  }

  async function saveRole() {
    if (!selectedMember) return;
    try {
      await api.put(`/api/orgs/${orgId}/members/${selectedMember.id}/role`, {
        role_id: selectedRoleId,
      });
      showToast('Rolle aktualisiert', 'success');
      setShowRoleModal(false);
      loadMembers();
    } catch {
      // Toast wird vom API-Client angezeigt
    }
  }

  function canManageRoles() {
    return userGlobalRole === 'super_admin' || userGlobalRole === 'super_mod';
  }

  if (!currentOrg) {
    return (
      <div className="empty-state">
        <UsersIcon size={40} strokeWidth={1.2} />
        <h3>Keine Organisation ausgewählt</h3>
        <p>Wähle eine Organisation in der Seitenleiste.</p>
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1100 }}>
      <div className="page-header">
        <div>
          <h1>Benutzer</h1>
          <p>Mitglieder von {currentOrg.name}</p>
        </div>
        <button className="btn btn-primary" onClick={openInvite}>
          <UserPlus size={16} /> Einladen
        </button>
      </div>

      <div className="section">
        <div className="section-header">
          <h2 style={{ fontSize: 15, margin: 0 }}>Mitglieder ({members.length})</h2>
        </div>

        {loading ? (
          <div className="empty-state"><p>Laden...</p></div>
        ) : members.length === 0 ? (
          <div className="empty-state">
            <UsersIcon size={40} strokeWidth={1.2} />
            <h3>Keine Mitglieder</h3>
            <p>Lade Benutzer über den "Einladen"-Button ein.</p>
          </div>
        ) : (
          <table className="player-table">
            <thead>
              {/* Keine E-Mail-Spalte: seit der Discord-Übernahme haben vorab
                  angelegte Konten ohnehin nur eine Platzhalter-Adresse
                  (discord-<id>@discord.invalid), und in einer Mitgliederliste
                  ist die Adresse weder nötig noch etwas, das jedes Mitglied
                  von allen anderen sehen muss. */}
              <tr>
                <th>Benutzername</th>
                <th>Rolle</th>
                <th>Beigetreten</th>
                <th>Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {members.map((m) => (
                <tr key={m.id}>
                  <td style={{ fontWeight: 500 }}>{m.username || `User #${m.user_id}`}</td>
                  <td>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                      {m.role === 'owner' && <Shield size={12} />}
                      <code>{m.role}</code>
                      {m.role_id && (
                        <span
                          className="badge"
                          style={{
                            backgroundColor: roles.find((r) => r.id === m.role_id)?.color || 'var(--acc)',
                            color: '#fff',
                            fontSize: '11px',
                            padding: '2px 6px',
                            borderRadius: '4px',
                          }}
                        >
                          {roles.find((r) => r.id === m.role_id)?.name || 'Rolle'}
                        </span>
                      )}
                    </span>
                  </td>
                  <td>{new Date(m.joined_at).toLocaleDateString('de-DE')}</td>
                  <td>
                    <div style={{ display: 'flex', gap: 4 }}>
                      {canManageRoles() && !m.is_owner && (
                        <button
                          className="icon-btn"
                          title="Rolle bearbeiten"
                          onClick={() => openRoleModal(m)}
                        >
                          <Edit size={14} />
                        </button>
                      )}
                      {m.role !== 'owner' && (
                        <button className="icon-btn" title="Entfernen" onClick={() => removeMember(m)}>
                          <Trash2 size={14} />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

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
          <label>Rolle</label>
          <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
            <option value="member">Member</option>
            <option value="admin">Admin</option>
          </select>
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowInvite(false)}>Abbrechen</button>
          <button
            className="btn btn-primary"
            onClick={inviteUser}
            disabled={!inviteUsername.trim() || inviting}
          >
            {inviting ? 'Einladen...' : 'Einladen'}
          </button>
        </div>
      </Modal>

      {/* Rollen-Editier-Modal */}
      <Modal title="Rolle bearbeiten" open={showRoleModal} onClose={() => setShowRoleModal(false)}>
        <div className="form-group">
          <label>Benutzer</label>
          <input
            value={selectedMember?.username || ''}
            disabled
            style={{ opacity: 0.7, cursor: 'not-allowed' }}
          />
        </div>
        <div className="form-group">
          <label>Rolle</label>
          <select
            value={selectedRoleId ?? ''}
            onChange={(e) => setSelectedRoleId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">-- Keine Rolle --</option>
            {roles.map((role) => (
              <option key={role.id} value={role.id}>
                {role.name}
              </option>
            ))}
          </select>
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowRoleModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={saveRole}>Speichern</button>
        </div>
      </Modal>
    </div>
  );
}
