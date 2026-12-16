import { useEffect, useState } from 'react';
import { Plus, Trash2, Edit, Users, Save } from 'lucide-react';
import { api, showToast } from '../../api/client';
import { useOrg } from '../../context/OrgContext';
import type { OrgRole, RoleTemplate, AvailablePermission } from '../../types';
import Modal from '../../components/Modal/Modal';
import './Roles.css';

export default function Roles() {
  const { currentOrg } = useOrg();
  const [roles, setRoles] = useState<OrgRole[]>([]);
  const [templates, setTemplates] = useState<RoleTemplate[]>([]);
  const [availablePermissions, setAvailablePermissions] = useState<AvailablePermission[]>([]);
  const [permissionCategories, setPermissionCategories] = useState<Record<string, string>>({});

  // Modal States
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [showEditModal, setShowEditModal] = useState(false);
  const [showPermissionsModal, setShowPermissionsModal] = useState(false);
  const [selectedRole, setSelectedRole] = useState<OrgRole | null>(null);

  // Form States
  const [newRoleName, setNewRoleName] = useState('');
  const [newRoleDescription, setNewRoleDescription] = useState('');
  const [newRoleColor, setNewRoleColor] = useState('#6366f1');
  const [newRolePermissions, setNewRolePermissions] = useState<string[]>([]);
  const [useTemplate, setUseTemplate] = useState<string>('');

  // Benutzerrolle für Berechtigungsprüfung
  const [userGlobalRole, setUserGlobalRole] = useState('user');
  const [userMembership, setUserMembership] = useState<{ is_owner: boolean; legacy_role: string | null } | null>(null);

  useEffect(() => {
    if (!currentOrg) return;
    loadRoles();
    loadTemplates();
    loadPermissions();
    api.get<{ global_role: string }>('/api/profile').then((p) => setUserGlobalRole(p.global_role)).catch(() => {});
    // Aktuelle Membership laden um Owner/Admin Status zu prüfen
    api.get<{ is_owner: boolean; legacy_role: string | null }>(`/api/orgs/${currentOrg.id}/me`).then((m) => setUserMembership(m)).catch(() => {});
  }, [currentOrg]);

  async function loadRoles() {
    if (!currentOrg) return;
    try {
      const data = await api.get<OrgRole[]>(`/api/orgs/${currentOrg.id}/roles`);
      setRoles(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error('Failed to load roles:', err);
    }
  }

  async function loadTemplates() {
    try {
      const data = await api.get<RoleTemplate[]>('/api/orgs/roles/templates');
      setTemplates(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error('Failed to load templates:', err);
    }
  }

  async function loadPermissions() {
    try {
      const data = await api.get<{ permissions: AvailablePermission[]; categories: Record<string, string> }>('/api/orgs/roles/permissions');
      setAvailablePermissions(data.permissions || []);
      setPermissionCategories(data.categories || {});
    } catch (err) {
      console.error('Failed to load permissions:', err);
    }
  }

  function openCreateModal() {
    setNewRoleName('');
    setNewRoleDescription('');
    setNewRoleColor('#6366f1');
    setNewRolePermissions([]);
    setUseTemplate('');
    setShowCreateModal(true);
  }

  function handleTemplateSelect(templateName: string) {
    const template = templates.find((t) => t.name === templateName);
    if (template) {
      setNewRoleName(template.name);
      setNewRoleDescription(template.description);
      setNewRoleColor(template.color || '#6366f1');
      setNewRolePermissions(template.permissions);
    }
  }

  async function createRole() {
    if (!currentOrg || !newRoleName.trim()) return;
    try {
      await api.post(`/api/orgs/${currentOrg.id}/roles`, {
        name: newRoleName.trim(),
        description: newRoleDescription.trim() || undefined,
        color: newRoleColor,
        permissions: newRolePermissions,
      });
      showToast('Rolle erstellt', 'success');
      setShowCreateModal(false);
      loadRoles();
    } catch (err) {
      console.error('Failed to create role:', err);
    }
  }

  async function deleteRole(role: OrgRole) {
    if (!currentOrg) return;
    if (!confirm(`Rolle "${role.name}" wirklich löschen?`)) return;
    try {
      await api.delete(`/api/orgs/${currentOrg.id}/roles/${role.id}`);
      showToast('Rolle gelöscht', 'success');
      loadRoles();
    } catch (err) {
      console.error('Failed to delete role:', err);
    }
  }

  function openEditModal(role: OrgRole) {
    setSelectedRole(role);
    setNewRoleName(role.name);
    setNewRoleDescription(role.description || '');
    setNewRoleColor(role.color || '#6366f1');
    setShowEditModal(true);
  }

  async function updateRole() {
    if (!currentOrg || !selectedRole) return;
    try {
      await api.put(`/api/orgs/${currentOrg.id}/roles/${selectedRole.id}`, {
        name: newRoleName.trim(),
        description: newRoleDescription.trim() || undefined,
        color: newRoleColor,
      });
      showToast('Rolle aktualisiert', 'success');
      setShowEditModal(false);
      setSelectedRole(null);
      loadRoles();
    } catch (err) {
      console.error('Failed to update role:', err);
    }
  }

  function openPermissionsModal(role: OrgRole) {
    setSelectedRole(role);
    setNewRolePermissions(role.permissions.map((p) => p.permission));
    setShowPermissionsModal(true);
  }

  async function savePermissions() {
    if (!currentOrg || !selectedRole) return;
    try {
      await api.put(`/api/orgs/${currentOrg.id}/roles/${selectedRole.id}/permissions`, newRolePermissions);
      showToast('Berechtigungen gespeichert', 'success');
      setShowPermissionsModal(false);
      setSelectedRole(null);
      loadRoles();
    } catch (err) {
      console.error('Failed to save permissions:', err);
    }
  }

  function togglePermission(permission: string) {
    if (newRolePermissions.includes(permission)) {
      setNewRolePermissions(newRolePermissions.filter((p) => p !== permission));
    } else {
      setNewRolePermissions([...newRolePermissions, permission]);
    }
  }

  function canManageRoles() {
    // Super Admin und Super Mod können immer Rollen verwalten
    if (userGlobalRole === 'super_admin' || userGlobalRole === 'super_mod') {
      return true;
    }
    // Owner und Admin in der Org können auch Rollen verwalten
    if (userMembership?.is_owner || userMembership?.legacy_role === 'admin') {
      return true;
    }
    return false;
  }

  // Nach Kategorien gruppieren
  function getPermissionsByCategory() {
    const categories: Record<string, AvailablePermission[]> = {};
    availablePermissions.forEach((perm) => {
      const category = perm.id.split('.')[0] || 'other';
      if (!categories[category]) {
        categories[category] = [];
      }
      categories[category].push(perm);
    });
    return categories;
  }

  if (!currentOrg) return <div className="empty-state"><p>Keine Organisation ausgewählt.</p></div>;

  const canManage = canManageRoles();

  return (
    <div className="roles-page">
      <div className="page-header">
        <div>
          <h1>Rollen verwalten</h1>
          <p>Organisation: {currentOrg.name}</p>
        </div>
        {canManage && (
          <button className="btn btn-primary" onClick={openCreateModal}>
            <Plus size={18} /> Neue Rolle
          </button>
        )}
      </div>

      <div className="roles-grid">
        {roles.map((role) => (
          <div key={role.id} className="role-card" style={{ borderLeftColor: role.color || undefined }}>
            <div className="role-header">
              <div className="role-title">
                <span className="role-name">{role.name}</span>
                {!role.is_custom && <span className="badge badge-system">System</span>}
                {role.is_custom && <span className="badge badge-custom">Custom</span>}
              </div>
              <div className="role-actions">
                <button className="icon-btn" title="Berechtigungen" onClick={() => openPermissionsModal(role)}>
                  <Save size={14} />
                </button>
                {canManage && (
                  <>
                    <button className="icon-btn" title="Bearbeiten" onClick={() => openEditModal(role)}>
                      <Edit size={14} />
                    </button>
                    {role.is_custom && role.member_count === 0 && (
                      <button className="icon-btn" title="Löschen" onClick={() => deleteRole(role)}>
                        <Trash2 size={14} />
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
            <p className="role-description">{role.description || 'Keine Beschreibung'}</p>
            <div className="role-meta">
              <span className="role-members">
                <Users size={12} /> {role.member_count} Mitglied{role.member_count !== 1 ? 'er' : ''}
              </span>
              {role.color && (
                <span className="role-color-preview" style={{ backgroundColor: role.color }} />
              )}
            </div>
            <div className="role-permissions-preview">
              {role.permissions.slice(0, 5).map((p, i) => (
                <code key={i} className="permission-tag">{p.permission}</code>
              ))}
              {role.permissions.length > 5 && (
                <span className="permission-more">+{role.permissions.length - 5} weitere</span>
              )}
            </div>
          </div>
        ))}
      </div>

      {/* Erstellen Modal */}
      <Modal title="Neue Rolle erstellen" open={showCreateModal} onClose={() => setShowCreateModal(false)}>
        <div className="form-group">
          <label>Vorlage (optional)</label>
          <select value={useTemplate} onChange={(e) => handleTemplateSelect(e.target.value)}>
            <option value="">-- Keine Vorlage --</option>
            {templates.map((t) => (
              <option key={t.name} value={t.name}>{t.name}</option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label>Rollenname</label>
          <input value={newRoleName} onChange={(e) => setNewRoleName(e.target.value)} placeholder="z.B. Moderator" />
        </div>
        <div className="form-group">
          <label>Beschreibung</label>
          <input value={newRoleDescription} onChange={(e) => setNewRoleDescription(e.target.value)} placeholder="Rolle beschreiben..." />
        </div>
        <div className="form-group">
          <label>Farbe</label>
          <input type="color" value={newRoleColor} onChange={(e) => setNewRoleColor(e.target.value)} />
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowCreateModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={createRole} disabled={!newRoleName.trim()}>Erstellen</button>
        </div>
      </Modal>

      {/* Bearbeiten Modal */}
      <Modal title="Rolle bearbeiten" open={showEditModal} onClose={() => setShowEditModal(false)}>
        <div className="form-group">
          <label>Rollenname</label>
          <input value={newRoleName} onChange={(e) => setNewRoleName(e.target.value)} />
        </div>
        <div className="form-group">
          <label>Beschreibung</label>
          <input value={newRoleDescription} onChange={(e) => setNewRoleDescription(e.target.value)} />
        </div>
        <div className="form-group">
          <label>Farbe</label>
          <input type="color" value={newRoleColor} onChange={(e) => setNewRoleColor(e.target.value)} />
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowEditModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={updateRole}>Speichern</button>
        </div>
      </Modal>

      {/* Berechtigungen Modal */}
      <Modal title="Berechtigungen bearbeiten" open={showPermissionsModal} onClose={() => setShowPermissionsModal(false)}>
        <div className="permissions-editor">
          {Object.entries(getPermissionsByCategory()).map(([category, perms]) => (
            <div key={category} className="permission-category">
              <h4 className="category-title">{permissionCategories[category] || category}</h4>
              <div className="permission-list">
                {perms.map((perm) => (
                  <label key={perm.id} className="permission-checkbox">
                    <input
                      type="checkbox"
                      checked={newRolePermissions.includes(perm.id)}
                      onChange={() => togglePermission(perm.id)}
                    />
                    <span>{perm.label}</span>
                    <code className="permission-id">{perm.id}</code>
                  </label>
                ))}
              </div>
            </div>
          ))}
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowPermissionsModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={savePermissions}>Speichern</button>
        </div>
      </Modal>
    </div>
  );
}
