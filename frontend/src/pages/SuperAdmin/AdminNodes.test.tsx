import { describe, expect, it, vi, beforeEach } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AdminNodes from './AdminNodes';
import OrgLimitsTab from './components/OrgLimitsTab';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}));

vi.mock('../../api/client', () => ({ api, showToast: vi.fn() }));

const ORGS = [{ id: 7, name: 'Alpha' }, { id: 8, name: 'Beta' }];

/** api.get je nach Pfad: Regionenliste bzw. Organisationen. */
function mockGet(regions: unknown) {
  api.get.mockImplementation((path: string) => Promise.resolve(path === '/api/orgs' ? ORGS : regions));
}

const REGIONS = {
  regions: [
    {
      id: 1, slug: 'standard', name: 'Standard', description: null, enabled: true, is_default: true, org_count: 2, org_ids: [7, 8],
      nodes: [{ id: 1, name: 'master', region_id: 1, is_local: true, status: 'online', wg_ip: null, public_host: null,
        max_cpu_cores: 0, max_ram_mb: 0, used_cpu_cores: 3, used_ram_mb: 6144, server_count: 3, last_seen_at: null, last_handshake: null }],
    },
    {
      id: 2, slug: 'nbg', name: 'Nürnberg', description: null, enabled: true, is_default: false, org_count: 1, org_ids: [7],
      nodes: [{ id: 2, name: 'nbg-1', region_id: 2, is_local: false, status: 'pending', wg_ip: '10.77.0.2', public_host: 'nbg1.example.test',
        max_cpu_cores: 8, max_ram_mb: 32768, used_cpu_cores: 0, used_ram_mb: 0, server_count: 0, last_seen_at: null, last_handshake: null }],
    },
  ],
  wireguard: { configured: true, endpoint: 'panel.example.test:51820', subnet: '10.77.0.0/24' },
};

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
});

describe('AdminNodes', () => {
  it('zeigt Regionen, Nodes, Status und Auslastung', async () => {
    mockGet(REGIONS);
    render(<MemoryRouter><AdminNodes /></MemoryRouter>);

    expect(await screen.findByText('freigegeben für: Alpha, Beta')).toBeInTheDocument();
    expect(await screen.findByText('nbg-1')).toBeInTheDocument();
    expect(screen.getByText('dieser Rechner')).toBeInTheDocument();
    expect(screen.getByText('Wartet auf Verbindung')).toBeInTheDocument();
    expect(screen.getByText('3 Kerne (kein Limit)')).toBeInTheDocument();
    expect(screen.getByText('0 / 8 Kerne')).toBeInTheDocument();
    expect(screen.getByText('0 / 32 GB')).toBeInTheDocument();
    // Der Master lässt sich nicht entfernen/neu verschlüsseln: nur ein Satz solcher Knöpfe (für nbg-1)
    expect(screen.getAllByTitle('Node entfernen')).toHaveLength(1);
    expect(screen.getAllByTitle('Neue Konfiguration erzeugen')).toHaveLength(1);
  });

  it('weist ohne WireGuard darauf hin und sperrt das Anlegen', async () => {
    mockGet({ ...REGIONS, wireguard: { configured: false, endpoint: null, subnet: '10.77.0.0/24' } });
    render(<MemoryRouter><AdminNodes /></MemoryRouter>);

    expect(await screen.findByText('WireGuard ist noch nicht eingerichtet.')).toBeInTheDocument();
    screen.getAllByRole('button', { name: /Node$/ }).forEach((b) => expect(b).toBeDisabled());
  });

  it('legt einen Node an und bietet die .conf einmalig zum Download an', async () => {
    mockGet(REGIONS);
    api.post.mockResolvedValue({ node: { ...REGIONS.regions[1].nodes[0], id: 3, name: 'nbg-2' }, filename: 'nbg-2.conf', config: '[Interface]\n' });
    render(<MemoryRouter><AdminNodes /></MemoryRouter>);
    await screen.findByText('nbg-1');

    fireEvent.click(screen.getAllByRole('button', { name: /Node$/ })[1]);
    fireEvent.change(screen.getByPlaceholderText('nbg-1'), { target: { value: 'NBG 2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Anlegen & Konfiguration erzeugen' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/admin/nodes', {
      name: 'nbg-2', region_id: 2, max_cpu_cores: 0, max_ram_mb: 0, public_host: null,
    }));
    expect(await screen.findByText('Konfiguration für nbg-2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /nbg-2\.conf herunterladen/ })).toBeInTheDocument();
    expect(screen.getByText(/sudo \.\/install\.sh slave nbg-2\.conf/)).toBeInTheDocument();
  });

  it('setzt von der Region aus, welche Organisationen sie nutzen dürfen', async () => {
    mockGet(REGIONS);
    api.put.mockResolvedValue({ org_ids: [7, 8] });
    render(<MemoryRouter><AdminNodes /></MemoryRouter>);
    await screen.findByText('nbg-1');

    fireEvent.click(screen.getAllByRole('button', { name: /Organisationen$/ })[1]);   // Region „Nürnberg“
    expect(await screen.findByText('Organisationen — Nürnberg')).toBeInTheDocument();
    const boxes = screen.getAllByRole('checkbox');
    expect(boxes[0]).toBeChecked();          // Alpha hat die Region schon
    expect(boxes[1]).not.toBeChecked();
    fireEvent.click(boxes[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Speichern' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/admin/regions/2/orgs', { org_ids: [7, 8] }));
  });
});

describe('OrgLimitsTab', () => {
  it('zeigt das Gesamtkontingent und speichert die erlaubten Regionen', async () => {
    api.get.mockImplementation((path: string) => {
      if (path === '/api/orgs/7') return Promise.resolve({ max_cpu_cores: 8, max_ram_mb: 16384, max_containers: 5 });
      if (path === '/api/admin/regions') return Promise.resolve(REGIONS);
      if (path === '/api/admin/orgs/7/regions') return Promise.resolve({ region_ids: [1] });
      return Promise.reject(new Error(path));
    });
    api.put.mockResolvedValue({ region_ids: [1, 2] });
    render(<MemoryRouter><OrgLimitsTab orgId={7} /></MemoryRouter>);

    expect(await screen.findByText(/8 CPU-Kerne · 16\.0 GB RAM · 5 Server/)).toBeInTheDocument();
    const boxes = await screen.findAllByRole('checkbox');
    await waitFor(() => expect(boxes[0]).toBeChecked());
    expect(boxes[1]).not.toBeChecked();
    const save = screen.getByRole('button', { name: 'Speichern' });
    expect(save).toBeDisabled();                       // nichts geändert

    fireEvent.click(boxes[1]);
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/admin/orgs/7/regions', { region_ids: [1, 2] }));
    await waitFor(() => expect(save).toBeDisabled());
  });
});
