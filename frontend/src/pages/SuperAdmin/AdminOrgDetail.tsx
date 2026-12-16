import { useState, useEffect } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { api } from '../../api/client';
import AdminPage from '../../components/AdminLayout/AdminPage';
import OrgOverviewTab from './components/OrgOverviewTab';
import OrgMembersTab from './components/OrgMembersTab';
import OrgBillingTab from './components/OrgBillingTab';
import OrgLimitsTab from './components/OrgLimitsTab';

export interface AdminOrg {
  id: number;
  name: string;
  slug?: string;
  created_at?: string;
  // Steuert, ob der Billing-Tab hier erscheint (gekoppelt an die Org-Sicht).
  // Umschalten geht in Super-Admin -> Organisationen -> Bearbeiten, also
  // außerhalb dieses Tabs — sonst käme man nach dem Abschalten nicht zurück.
  billing_enabled?: boolean;
}

const TABS = [
  { id: 'overview', label: 'Übersicht' },
  { id: 'members', label: 'Mitglieder' },
  { id: 'billing', label: 'Billing' },
  { id: 'limits', label: 'Limits' },
] as const;
type TabId = (typeof TABS)[number]['id'];

export default function AdminOrgDetail() {
  const { orgId } = useParams<{ orgId: string }>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [org, setOrg] = useState<AdminOrg | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const requestedTab = (searchParams.get('tab') as TabId) || 'overview';
  const setTab = (id: TabId) => setSearchParams({ tab: id });

  // Billing pro Org abschaltbar: Tab ausblenden, und wenn jemand mit
  // ?tab=billing hereinkommt (Lesezeichen, alter Link), auf die Übersicht
  // zurückfallen statt einen leeren Bereich zu zeigen.
  const billingEnabled = org?.billing_enabled !== false;
  const visibleTabs = TABS.filter((t) => t.id !== 'billing' || billingEnabled);
  const activeTab: TabId =
    requestedTab === 'billing' && !billingEnabled ? 'overview' : requestedTab;

  useEffect(() => {
    if (!orgId) return;
    setLoading(true);
    // GET /api/admin/orgs/{id} existiert nicht (404) — die Seite lief dadurch
    // immer in "Organisation nicht gefunden". Korrekt ist /api/orgs/{id}:
    // require_membership() lässt Super-Admins ohne Membership durch und
    // liefert OrgResponse inkl. billing_enabled.
    api
      .get<AdminOrg>(`/api/orgs/${orgId}`)
      .then(setOrg)
      .catch(() => setError('Organisation nicht gefunden'))
      .finally(() => setLoading(false));
  }, [orgId]);

  if (loading) {
    return (
      <AdminPage title="Lade...">
        <p>Lade Organisation…</p>
      </AdminPage>
    );
  }

  if (error || !org) {
    return (
      <AdminPage
        title="Fehler"
        actions={
          <button className="btn" onClick={() => navigate('/admin/orgs')}>
            <ArrowLeft size={14} /> Zurück
          </button>
        }
      >
        <p>{error || 'Unbekannt'}</p>
      </AdminPage>
    );
  }

  return (
    <AdminPage
      title={org.name}
      subtitle={`Organisation #${org.id}`}
      actions={
        <button className="btn" onClick={() => navigate('/admin/orgs')}>
          <ArrowLeft size={14} /> Zurück
        </button>
      }
    >
      <div className="tab-bar">
        {visibleTabs.map((t) => (
          <button
            key={t.id}
            className={`tab-item ${activeTab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {activeTab === 'overview' && <OrgOverviewTab org={org} />}
      {activeTab === 'members' && <OrgMembersTab orgId={org.id} />}
      {activeTab === 'billing' && billingEnabled && <OrgBillingTab orgId={org.id} />}
      {activeTab === 'limits' && <OrgLimitsTab orgId={org.id} />}
    </AdminPage>
  );
}
