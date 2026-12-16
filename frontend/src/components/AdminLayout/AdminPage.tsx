import type { ReactNode } from 'react';
import './AdminPage.css';

interface AdminPageProps {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  children: ReactNode;
}

export default function AdminPage({ title, subtitle, actions, children }: AdminPageProps) {
  return (
    <div className="admin-page">
      <header className="admin-page-header">
        <div>
          <h1 className="admin-page-title">{title}</h1>
          {subtitle && <p className="admin-page-subtitle">{subtitle}</p>}
        </div>
        {actions && <div className="admin-page-actions">{actions}</div>}
      </header>
      <div className="admin-page-content">{children}</div>
    </div>
  );
}
