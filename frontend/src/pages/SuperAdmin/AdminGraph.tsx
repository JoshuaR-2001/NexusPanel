import { Navigate } from 'react-router-dom';
import { Network } from 'lucide-react';
import { isOperator } from '../../utils/auth';

/**
 * Super-Admin-Ansicht der graphify-Visualisierung. Bindet die vom Backend
 * unter /api/admin/graph ausgelieferte, selbst-enthaltene graph.html per
 * iframe ein (vis-network vom unpkg-CDN, Graph-Daten inline — kein fetch).
 *
 * sandbox="allow-scripts" OHNE allow-same-origin: vis-network läuft, aber
 * das iframe bekommt eine opaque Origin — kein Same-Origin-/Cookie-Zugriff
 * ins NP möglich (graph.html braucht nur die inline-Daten + CDN-Script).
 * Defense-in-depth neben der serverseitigen Super-Admin-Prüfung.
 *
 * Clientseitiger isOperator()-Guard fängt Nicht-Admins vor dem Render ab;
 * die eigentliche Autorisierung leistet das Backend (_require_super_admin).
 */
export default function AdminGraph() {
  if (!isOperator()) {
    return <Navigate to="/admin/dashboard" replace />;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: 'calc(100vh - 72px)' }}>
      <header
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '10px 16px',
          background: 'linear-gradient(90deg, #1a1a2e, #16213e)',
          borderBottom: '2px solid #4E79A7',
          color: '#e0e0e0',
        }}
      >
        <Network size={20} color="#4E79A7" />
        <div>
          <div style={{ fontSize: 15, fontWeight: 700 }}>Knowledge Graph</div>
          <div style={{ fontSize: 11, color: '#888' }}>
            graphify-Visualisierung des NexusPanel-Repo · Super-Admin
          </div>
        </div>
      </header>
      <iframe
        src="/api/admin/graph"
        title="NexusPanel Knowledge Graph"
        sandbox="allow-scripts"
        style={{ flex: 1, minHeight: 0, width: '100%', border: 0, background: '#0f0f1a' }}
      />
    </div>
  );
}