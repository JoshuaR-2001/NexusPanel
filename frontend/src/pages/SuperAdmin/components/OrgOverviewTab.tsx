import type { AdminOrg } from '../AdminOrgDetail';

export default function OrgOverviewTab({ org }: { org: AdminOrg }) {
  return (
    <div className="section">
      <dl style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: 8, margin: 0 }}>
        <dt style={{ color: 'var(--txt-mut)' }}>Name</dt>
        <dd style={{ margin: 0 }}>{org.name}</dd>
        <dt style={{ color: 'var(--txt-mut)' }}>Slug</dt>
        <dd style={{ margin: 0 }}>{org.slug ?? '—'}</dd>
        <dt style={{ color: 'var(--txt-mut)' }}>ID</dt>
        <dd style={{ margin: 0 }}>{org.id}</dd>
        <dt style={{ color: 'var(--txt-mut)' }}>Erstellt</dt>
        <dd style={{ margin: 0 }}>{org.created_at ?? '—'}</dd>
      </dl>
    </div>
  );
}
