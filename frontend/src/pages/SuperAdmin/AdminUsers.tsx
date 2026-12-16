import { useEffect, useState } from 'react';
import { Plus, Pencil, Trash2, KeyRound } from 'lucide-react';
import { api, showToast } from '../../api/client';
import type { User } from '../../types';
import Modal from '../../components/Modal/Modal';
import { PASSWORD_MIN_LENGTH } from '../../utils/password';

export default function AdminUsers() {
  const [users, setUsers] = useState<User[]>([]);
  const [showModal, setShowModal] = useState(false);
  const [editing, setEditing] = useState<User | null>(null);
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('user');
  const [error, setError] = useState('');

  // Passwort-Reset
  const [showPwModal, setShowPwModal] = useState(false);
  const [pwResetUser, setPwResetUser] = useState<User | null>(null);
  const [newPassword, setNewPassword] = useState('');
  const [pwError, setPwError] = useState('');

  useEffect(() => { loadUsers(); }, []);

  async function loadUsers() {
    try {
      const list = await api.get<User[]>('/api/users');
      setUsers(Array.isArray(list) ? list : []);
    } catch { /* */ }
  }

  function openCreate() {
    setEditing(null);
    setUsername(''); setEmail(''); setPassword(''); setRole('user');
    setError('');
    setShowModal(true);
  }

  function openEdit(user: User) {
    setEditing(user);
    setUsername(user.username); setEmail(user.email); setPassword(''); setRole(user.global_role);
    setError('');
    setShowModal(true);
  }

  async function save() {
    setError('');
    try {
      if (editing) {
        const updated = await api.put<User>(`/api/users/${editing.id}`, { email, global_role: role });
        setUsers(users.map((u) => (u.id === editing.id ? updated : u)));
      } else {
        // Admin-Endpoint statt Self-Signup: /api/auth/register ist bei
        // ALLOW_REGISTRATION=false auch für Super-Admins gesperrt, und die
        // Rolle wird hier direkt mitgegeben (kein zweiter PUT nötig).
        const created = await api.post<User>('/api/users', { username, email, password, global_role: role });
        setUsers([...users, created]);
      }
      setShowModal(false);
    } catch (err) { setError(err instanceof Error ? err.message : 'Fehler'); }
  }

  function openPwReset(user: User) {
    setPwResetUser(user);
    setNewPassword('');
    setPwError('');
    setShowPwModal(true);
  }

  async function resetPassword() {
    if (!pwResetUser || !newPassword.trim()) return;
    setPwError('');
    try {
      await api.put(`/api/users/${pwResetUser.id}/reset-password`, { new_password: newPassword });
      showToast(`Passwort für "${pwResetUser.username}" zurückgesetzt`, 'success');
      setShowPwModal(false);
    } catch (err) { setPwError(err instanceof Error ? err.message : 'Fehler'); }
  }

  async function toggleActive(userId: number, active: boolean) {
    try {
      const updated = await api.put<User>(`/api/users/${userId}`, { is_active: active });
      setUsers(users.map((u) => (u.id === userId ? updated : u)));
    } catch { /* */ }
  }

  return (
    <>
      <div className="section">
        <div className="section-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ fontSize: 15, margin: 0 }}>Alle Benutzer</h2>
          <button className="btn btn-primary btn-sm" onClick={openCreate}><Plus size={14} /> Benutzer erstellen</button>
        </div>
        <table className="player-table">
          <thead>
            <tr><th>ID</th><th>Benutzername</th><th>E-Mail</th><th>Rolle</th><th>Status</th><th>Erstellt</th><th>Aktionen</th></tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <tr key={user.id}>
                <td>{user.id}</td>
                <td style={{ fontWeight: 500 }}>{user.username}</td>
                <td>{user.email}</td>
                <td>
                  <select value={user.global_role} onChange={(e) => {
                    api.put<User>(`/api/users/${user.id}`, { global_role: e.target.value })
                      .then((updated) => setUsers(users.map((u) => (u.id === user.id ? updated : u)))).catch(() => {});
                  }} style={{ padding: '4px 8px', fontSize: 12, width: 'auto' }}>
                    <option value="user">User</option>
                    <option value="super_mod">Super Mod</option>
                    <option value="super_admin">Super Admin</option>
                  </select>
                </td>
                <td>
                  <button className={`player-action ${!user.is_active ? 'danger' : ''}`} onClick={() => toggleActive(user.id, !user.is_active)}>
                    {user.is_active ? 'Aktiv' : 'Gesperrt'}
                  </button>
                </td>
                <td>{new Date(user.created_at).toLocaleDateString('de-DE')}</td>
                <td>
                  <div style={{ display: 'flex', gap: 4 }}>
                    <button className="icon-btn" title="Bearbeiten" onClick={() => openEdit(user)}><Pencil size={14} /></button>
                    <button className="icon-btn" title="Passwort zurücksetzen" onClick={() => openPwReset(user)}><KeyRound size={14} /></button>
                    <button className="icon-btn" title="Deaktivieren" onClick={() => { if (confirm(`"${user.username}" deaktivieren?`)) toggleActive(user.id, false); }}><Trash2 size={14} /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal title={editing ? `Benutzer bearbeiten — ${editing.username}` : 'Benutzer erstellen'} open={showModal} onClose={() => setShowModal(false)}>
        {error && <div className="login-error">{error}</div>}
        {!editing && <div className="form-group"><label>Benutzername</label><input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="max.mustermann" /></div>}
        <div className="form-group"><label>E-Mail</label><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="max@example.com" /></div>
        {!editing && <div className="form-group"><label>Passwort (mindestens {PASSWORD_MIN_LENGTH} Zeichen)</label><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" /></div>}
        <div className="form-group"><label>Globale Rolle</label>
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="user">User</option><option value="super_mod">Super Mod</option><option value="super_admin">Super Admin</option>
          </select>
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={save}>{editing ? 'Speichern' : 'Erstellen'}</button>
        </div>
      </Modal>

      <Modal title={`Passwort zurücksetzen — ${pwResetUser?.username ?? ''}`} open={showPwModal} onClose={() => setShowPwModal(false)}>
        {pwError && <div className="login-error">{pwError}</div>}
        <div className="form-group">
          <label>Neues Passwort (mindestens {PASSWORD_MIN_LENGTH} Zeichen)</label>
          <input type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} placeholder="Neues Passwort eingeben" />
          {newPassword.length > 0 && newPassword.length < PASSWORD_MIN_LENGTH && (
            <small className="form-hint">
              Noch {PASSWORD_MIN_LENGTH - newPassword.length} Zeichen bis zur Mindestlänge.
            </small>
          )}
        </div>
        <div className="modal-actions">
          <button className="btn btn-secondary" onClick={() => setShowPwModal(false)}>Abbrechen</button>
          <button className="btn btn-primary" onClick={resetPassword} disabled={newPassword.trim().length < PASSWORD_MIN_LENGTH}>Passwort setzen</button>
        </div>
      </Modal>
    </>
  );
}
