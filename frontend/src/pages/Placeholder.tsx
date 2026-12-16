import { Construction } from 'lucide-react';

export default function Placeholder({ title }: { title: string }) {
  return (
    <div style={{ maxWidth: 1100 }}>
      <div className="page-header">
        <h1>{title}</h1>
        <p>Diese Seite wird noch entwickelt.</p>
      </div>
      <div className="section">
        <div className="empty-state">
          <Construction size={40} strokeWidth={1.2} />
          <h3>In Entwicklung</h3>
          <p>Dieses Feature wird in einem kommenden Update verfügbar sein.</p>
        </div>
      </div>
    </div>
  );
}
