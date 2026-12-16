import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { OrgProvider } from './context/OrgContext';
import { ThemeProvider } from './context/ThemeContext';
// Live-Ereignisse und Toasts hängen bewusst INNERHALB von ProtectedRoute:
// auf der Login-Seite gibt es noch kein Auth-Cookie, ein WebSocket-Versuch
// liefe dort nur in den Reconnect-Backoff.
import { EventsProvider } from './context/EventsContext';
import { ToastProvider } from './components/ui/Toast';
import { isAuthenticated } from './utils/auth';
import Layout from './components/Layout/Layout';
import Dashboard from './pages/Dashboard/Dashboard';
import ServerList from './pages/ServerDetail/ServerList';
import ServerDetail from './pages/ServerDetail/ServerDetail';
import Templates from './pages/Templates/Templates';
import CreateServer from './pages/Templates/CreateServer';
import BuilderList from './pages/Templates/Builder/BuilderList';
import BuilderForm from './pages/Templates/Builder/BuilderForm';
import MultiNodeDocs from './pages/Docs/MultiNodeDocs';
import TemplateDocs from './pages/Docs/TemplateDocs';
import Billing from './pages/Billing/Billing';
import AdminLayout from './pages/SuperAdmin/AdminLayout';
import AdminUsers from './pages/SuperAdmin/AdminUsers';
import AdminOrgs from './pages/SuperAdmin/AdminOrgs';
import AdminOrgDetail from './pages/SuperAdmin/AdminOrgDetail';
import AdminTickets from './pages/SuperAdmin/AdminTickets';
import AdminDashboard from './pages/SuperAdmin/AdminDashboard';
import AdminHealth from './pages/SuperAdmin/AdminHealth';
import AdminBackups from './pages/SuperAdmin/AdminBackups';
import AdminSchedules from './pages/SuperAdmin/AdminSchedules';
import AdminSecurity from './pages/SuperAdmin/AdminSecurity';
import AdminGraph from './pages/SuperAdmin/AdminGraph';
import AdminNodes from './pages/SuperAdmin/AdminNodes';
import GlobalBillingSettings from './pages/SuperAdmin/GlobalBillingSettings';
import OrgSettings from './pages/OrgSettings/OrgSettings';
import Roles from './pages/Roles/Roles';
import Login from './pages/Login/Login';
import UsersPage from './pages/Users/Users';
import Profile from './pages/Profile/Profile';
import Activity from './pages/Activity/Activity';
import Tickets from './pages/Tickets/Tickets';
import CreateTicket from './pages/Tickets/CreateTicket';
import TicketDetail from './pages/Tickets/TicketDetail';

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  // K7: Auth-Cookies werden vom Backend gesetzt (auch beim OIDC-Callback).
  // Der frühere `?token=…`-URL-Parameter-Übernahme-Pfad ist entfallen —
  // er ließ gefälschte JWTs in den Storage stopfen (K7-Report Punkt „HOCH").
  // Falls doch noch ein `?token=` in der URL steht (Alt-Bookmark), wird er
  // hier aufgeräumt, aber nicht mehr angenommen.
  const params = new URLSearchParams(window.location.search);
  if (params.has('token')) {
    window.history.replaceState({}, '', window.location.pathname);
  }

  if (!isAuthenticated()) {
    return <Navigate to="/login" replace />;
  }
  return <>{children}</>;
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />

        {/* Admin-Bereich — eigenes Layout, NICHT im User-Layout verschachtelt. */}
        <Route
          path="/admin"
          element={
            <ProtectedRoute>
              <OrgProvider>
                <ThemeProvider>
                  <EventsProvider>
                    <ToastProvider>
                      <AdminLayout />
                    </ToastProvider>
                  </EventsProvider>
                </ThemeProvider>
              </OrgProvider>
            </ProtectedRoute>
          }
        >
          <Route index element={<Navigate to="dashboard" replace />} />
          <Route path="dashboard" element={<AdminDashboard />} />
          <Route path="health" element={<AdminHealth />} />
          <Route path="users" element={<AdminUsers />} />
          <Route path="tickets" element={<AdminTickets />} />
          <Route path="orgs" element={<AdminOrgs />} />
          <Route path="orgs/:orgId" element={<AdminOrgDetail />} />
          <Route path="backups" element={<AdminBackups />} />
          <Route path="schedules" element={<AdminSchedules />} />
          <Route path="security" element={<AdminSecurity />} />
          <Route path="graph" element={<AdminGraph />} />
          <Route path="nodes" element={<AdminNodes />} />
          <Route path="system/billing" element={<GlobalBillingSettings />} />
          {/* Redirects alter Pfade */}
          <Route path="billing/settings" element={<Navigate to="/admin/system/billing" replace />} />
          <Route path="templates" element={<Navigate to="/admin/dashboard" replace />} />
        </Route>

        {/* User-Panel */}
        <Route
          path="/"
          element={
            <ProtectedRoute>
              <OrgProvider>
                <ThemeProvider>
                  <EventsProvider>
                    <ToastProvider>
                      <Layout />
                    </ToastProvider>
                  </EventsProvider>
                </ThemeProvider>
              </OrgProvider>
            </ProtectedRoute>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="servers" element={<ServerList />} />
          <Route path="servers/:orgId/:serverId" element={<ServerDetail />} />
          <Route path="templates" element={<Templates />} />
          <Route path="templates/builder" element={<BuilderList />} />
          <Route path="templates/builder/:templateId" element={<BuilderForm />} />
          <Route path="templates/:slug/create" element={<CreateServer />} />
          {/* Template-Wiki — verlinkt vom Dokumentation-Knopf auf der
              Templates-Seite und im Builder. */}
          <Route path="docs" element={<Navigate to="/docs/templates" replace />} />
          <Route path="docs/templates" element={<TemplateDocs />} />
          <Route path="docs/multi-node" element={<MultiNodeDocs />} />
          <Route path="users" element={<UsersPage />} />
          <Route path="billing" element={<Billing />} />
          <Route path="settings" element={<OrgSettings />} />
          <Route path="roles" element={<Roles />} />
          <Route path="tickets" element={<Tickets />} />
          <Route path="tickets/new" element={<CreateTicket />} />
          <Route path="tickets/:id" element={<TicketDetail />} />
          <Route path="profile" element={<Profile />} />
          <Route path="activity" element={<Activity />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
