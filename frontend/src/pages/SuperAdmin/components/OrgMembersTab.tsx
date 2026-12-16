import { useEffect, useState } from 'react';
import { api } from '../../../api/client';

interface Member {
  id: number;
  user_id: number;
  username?: string;
  role_name?: string;
  joined_at?: string;
}

export default function OrgMembersTab({ orgId }: { orgId: number }) {
  const [members, setMembers] = useState<Member[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setLoading(true);
    // `/api/admin/orgs/{id}/members` existiert nicht (HTTP 404) — dieser Tab
    // lief dadurch immer in die Fehlermeldung. Korrekt ist `/api/orgs/{id}/members`:
    // die Berechtigung `member.view` lässt Super-Admins per Bypass durch, und die
    // Antwort enthält username, role_name und joined_at.
    api
      .get<Member[]>(`/api/orgs/${orgId}/members`)
      .then((rows) => setMembers(Array.isArray(rows) ? rows : []))
      .catch(() => setError('Mitglieder konnten nicht geladen werden.'))
      .finally(() => setLoading(false));
  }, [orgId]);

  if (loading) return <p>Lade...</p>;
  if (error)
    return (
      <div className="section">
        <p style={{ color: '#e08080' }}>{error}</p>
      </div>
    );
  if (members.length === 0)
    return (
      <div className="section">
        <p>Keine Mitglieder.</p>
      </div>
    );

  return (
    <div className="section">
      <table className="table">
        <thead>
          {/* Keine E-Mail-Spalte (Vorgabe): stattdessen der Benutzername —
              eine Tabelle aus nackter User-ID und Rolle wäre nicht lesbar. */}
          <tr>
            <th>Benutzername</th>
            <th>Rolle</th>
            <th>Beigetreten</th>
          </tr>
        </thead>
        <tbody>
          {members.map((m) => (
            <tr key={m.id}>
              <td>{m.username || `User #${m.user_id}`}</td>
              <td>{m.role_name ?? '—'}</td>
              <td>
                {m.joined_at ? new Date(m.joined_at).toLocaleDateString('de-DE') : '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
