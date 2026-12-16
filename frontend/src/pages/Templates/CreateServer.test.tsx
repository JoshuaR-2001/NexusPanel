import { describe, expect, it, vi, beforeEach } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { render, screen } from '@testing-library/react';
import CreateServer from './CreateServer';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
const org = vi.hoisted(() => ({ value: { orgs: [] as unknown[], currentOrg: null as { id: number; name: string } | null } }));

vi.mock('../../api/client', () => ({ api, showToast: vi.fn() }));
vi.mock('../../context/OrgContext', () => ({ useOrg: () => org.value }));

// Schlanke Listeneinträge (Punkt 14) — ohne config_fields.
const KARTEN = [
  { id: 1, slug: 'sys_spiel', name: 'Sys Spiel', scope: 'global' },
  { id: 5, slug: 'eigenes', name: 'Eigenes', scope: 'org' },
];

function detail(name: string) {
  return { name, slug: 'x', config_fields: [] };
}

function mockGet() {
  api.get.mockImplementation((path: string) => {
    if (path.endsWith('/templates')) return Promise.resolve(KARTEN);
    if (path === '/api/orgs/7/templates/5') return Promise.resolve(detail('Eigenes Detail'));
    if (path === '/api/templates/sys_spiel') return Promise.resolve(detail('Sys Detail'));
    return Promise.resolve([]);
  });
}

function renderFor(slug: string) {
  render(
    <MemoryRouter initialEntries={[`/templates/${slug}/create`]}>
      <Routes><Route path="/templates/:slug/create" element={<CreateServer />} /></Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  org.value = { orgs: [{ id: 7, name: 'Alpha' }], currentOrg: { id: 7, name: 'Alpha' } };
  mockGet();
});

describe('CreateServer', () => {
  it('holt eine Org-Vorlage per Einzelabruf über die ID', async () => {
    renderFor('eigenes');
    expect(await screen.findByText(/Eigenes Detail — Schritt 1/)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/api/orgs/7/templates');
    expect(api.get).toHaveBeenCalledWith('/api/orgs/7/templates/5');
    expect(api.get).not.toHaveBeenCalledWith('/api/templates/eigenes');
  });

  it('holt eine System-Vorlage per Slug', async () => {
    renderFor('sys_spiel');
    expect(await screen.findByText(/Sys Detail — Schritt 1/)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/api/templates/sys_spiel');
  });

  it('ohne Org: System-Liste, dann Einzelabruf per Slug', async () => {
    org.value = { orgs: [], currentOrg: null };
    renderFor('sys_spiel');
    expect(await screen.findByText(/Sys Detail — Schritt 1/)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/api/templates');
    expect(api.get).toHaveBeenCalledWith('/api/templates/sys_spiel');
  });
});
