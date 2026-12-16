import Shell from '../../shell/Shell';

/**
 * Betreiber-Ebene. Dieselbe Shell wie die Org-Ebene — der Cyan-Modus ergibt
 * sich aus der Route (/admin/*). `admin-theme.css` und `AdminSidebar` sind
 * damit entfallen (Spec §4.2).
 */
export default function AdminLayout() {
  return <Shell />;
}
