import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { act, render, screen, waitFor } from '@testing-library/react';
import ServerList from './ServerList';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('../../api/client', () => ({ api }));
const live = vi.hoisted(() => ({ handler: (() => undefined) as (e: { type: string; data?: unknown }) => void }));
vi.mock('../../context/EventsContext', () => ({
  useLiveTopic: (_t: string | null, h: (e: { type: string; data?: unknown }) => void) => { live.handler = h; },
}));
vi.mock('../../context/OrgContext', () => ({ useOrg: () => ({ currentOrg: { id: 1, name: 'Org' } }) }));

const s = (id: number) => ({ id, org_id: 1, name: `s${id}`, status: 'running', template_name: 'mc', cpu_limit: 1, ram_limit_mb: 1024 });
let list = [s(1), s(2)];
const calls = (url: string) => api.get.mock.calls.filter(([u]) => u === url).length;

beforeEach(() => {
  list = [s(1), s(2)];
  api.get.mockReset().mockImplementation((url: string) => {
    if (url.endsWith('/regions/servers')) return Promise.resolve({ 1: { region_name: 'Nord' }, 2: { region_name: 'Süd' } });
    if (url.endsWith('/servers')) return Promise.resolve(list);
    return Promise.resolve([{}, {}]);
  });
});

describe('ServerList: Regionen', () => {
  it('lädt Regionen einmal je Org und die Zuordnung erst nach der Liste und bei neuen Servern', async () => {
    render(<MemoryRouter><ServerList /></MemoryRouter>);
    expect(await screen.findByText(/· Nord/)).toBeInTheDocument();
    expect(calls('/api/orgs/1/regions')).toBe(1);
    expect(calls('/api/orgs/1/regions/servers')).toBe(1);

    act(() => live.handler({ type: 'server.status', data: { server_id: 1, status: 'stopped' } }));
    await new Promise((r) => setTimeout(r, 0));
    expect(calls('/api/orgs/1/regions/servers')).toBe(1);

    list = [s(1), s(2), s(3)];
    act(() => live.handler({ type: 'server.created' }));
    await screen.findByText('s3');
    await waitFor(() => expect(calls('/api/orgs/1/regions/servers')).toBe(2));
    expect(calls('/api/orgs/1/regions')).toBe(1);
  });
});
