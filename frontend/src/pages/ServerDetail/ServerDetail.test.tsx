import { describe, expect, it, vi, beforeEach } from 'vitest';
import { StrictMode } from 'react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { fireEvent, render, screen } from '@testing-library/react';
import ServerDetail from './ServerDetail';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() }));

vi.mock('../../api/client', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../api/client')>();
  return { api, ApiError: real.ApiError, showToast: vi.fn() };
});
const live = vi.hoisted(() => ({ handler: (() => undefined) as (e: { type: string }) => void }));
vi.mock('../../context/EventsContext', () => ({
  useLiveTopic: (_topic: string | null, handler: (e: { type: string }) => void) => { live.handler = handler; },
}));

const { ApiError } = await import('../../api/client');

function renderAt() {
  render(
    <MemoryRouter initialEntries={['/orgs/1/servers/5']}>
      <Routes>
        <Route path="/" element={<p>Startseite</p>} />
        <Route path="/orgs/:orgId/servers/:serverId" element={<ServerDetail />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
});

describe('ServerDetail: Ladefehler', () => {
  it.each([404, 403])('verlässt die Seite bei %i', async (status) => {
    api.get.mockRejectedValue(new ApiError(status, 'X', 'weg'));
    renderAt();
    expect(await screen.findByText('Startseite')).toBeInTheDocument();
  });

  it.each([
    ['502', new ApiError(502, 'UNKNOWN', 'Bad Gateway')],
    ['Netzwerkfehler', new TypeError('Failed to fetch')],
  ])('bleibt bei %s stehen', async (_name, error) => {
    api.get.mockRejectedValue(error);
    renderAt();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText('Startseite')).not.toBeInTheDocument();
    expect(screen.getByText('Laden...')).toBeInTheDocument();
  });
});

describe('ServerDetail: Serverwechsel', () => {
  it('baut beim Wechsel neu auf und zeigt nicht mehr den alten Server', async () => {
    api.get.mockImplementation((url: string) => {
      if (url === '/api/orgs/1/servers/5') {
        return Promise.resolve({ id: 5, org_id: 1, name: 'Alpha', template_name: 'x', container_id: 'c5', status: 'running', cpu_limit: 1, ram_limit_mb: 1024, port_mappings: null, domain: null, game_config: null, created_at: '' });
      }
      if (url === '/api/orgs/1/servers/6') return new Promise(() => undefined); // Antwort steht noch aus
      return Promise.reject(new ApiError(404, 'X', 'weg'));
    });
    render(
      <MemoryRouter initialEntries={['/orgs/1/servers/5']}>
        <Link to="/orgs/1/servers/6">Beta</Link>
        <Routes>
          <Route path="/orgs/:orgId/servers/:serverId" element={<ServerDetail />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();

    fireEvent.click(screen.getByText('Beta'));

    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/orgs/1/servers/6'));
    expect(screen.queryByRole('heading', { name: 'Alpha' })).not.toBeInTheDocument();
    expect(screen.getByText('Laden...')).toBeInTheDocument();
  });
});

describe('ServerDetail: Abo entzogen', () => {
  it('lädt bei denied nach und verlässt die Seite, wenn das Recht weg ist', async () => {
    api.get.mockImplementation((url: string) =>
      url === '/api/orgs/1/servers/5'
        ? Promise.resolve({ id: 5, org_id: 1, name: 'Alpha', template_name: 'x', container_id: 'c5', status: 'running', cpu_limit: 1, ram_limit_mb: 1024, port_mappings: null, domain: null, game_config: null, created_at: '' })
        : Promise.reject(new ApiError(404, 'X', 'weg')),
    );
    renderAt();
    expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();

    api.get.mockRejectedValue(new ApiError(403, 'X', 'kein Zugriff'));
    live.handler({ type: 'denied' });

    expect(await screen.findByText('Startseite')).toBeInTheDocument();
  });
});

describe('ServerDetail: Statusereignis', () => {
  const alpha = { id: 5, org_id: 1, name: 'Alpha', template_name: 'x', container_id: 'c5', status: 'running', cpu_limit: 1, ram_limit_mb: 1024, port_mappings: null, domain: null, game_config: null, created_at: '' };
  const serverLoads = () => api.get.mock.calls.filter(([url]) => url === '/api/orgs/1/servers/5').length;

  it('lädt genau einmal nach, wenn die Container-ID wechselt, sonst nicht', async () => {
    api.get.mockImplementation((url: string) =>
      url === '/api/orgs/1/servers/5' ? Promise.resolve(alpha) : Promise.reject(new ApiError(404, 'X', 'weg')),
    );
    // StrictMode ruft Updater doppelt auf — eine Nebenwirkung im Updater lüde zweimal.
    render(
      <StrictMode>
        <MemoryRouter initialEntries={['/orgs/1/servers/5']}>
          <Routes>
            <Route path="/orgs/:orgId/servers/:serverId" element={<ServerDetail />} />
          </Routes>
        </MemoryRouter>
      </StrictMode>,
    );
    expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();
    const before = serverLoads();

    live.handler({ type: 'server.status', data: { status: 'stopped', container_id: 'c5' } } as never);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(serverLoads()).toBe(before);

    live.handler({ type: 'server.status', data: { status: 'running', container_id: 'neu' } } as never);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(serverLoads()).toBe(before + 1);
  });
});

describe('ServerDetail: Vorlage und Standort seltener laden', () => {
  const base = { id: 5, org_id: 1, name: 'Alpha', template_name: 'x', container_id: 'c5', status: 'running', cpu_limit: 1, ram_limit_mb: 1024, port_mappings: null, domain: null, game_config: null, created_at: '' };
  const count = (url: string) => api.get.mock.calls.filter(([u]) => u === url).length;
  const tick = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));

  it('lädt die Vorlage nur bei geändertem Namen und nach einem Fehlschlag neu', async () => {
    let current = { ...base };
    let templateFails = false;
    api.get.mockImplementation((url: string) => {
      if (url === '/api/orgs/1/servers/5') return Promise.resolve(current);
      if (url.startsWith('/api/templates/')) {
        return templateFails ? Promise.reject(new ApiError(502, 'X', 'weg')) : Promise.resolve({ name: url.slice(15), tabs: [] });
      }
      if (url.endsWith('/location')) return Promise.resolve({ region_id: 1, region_name: 'R', connect_host: null });
      return Promise.reject(new ApiError(404, 'X', 'weg'));
    });
    renderAt();
    expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();
    await vi.waitFor(() => expect(count('/api/templates/x')).toBe(1));

    live.handler({ type: 'server.updated' });
    await tick(20);
    expect(count('/api/orgs/1/servers/5')).toBe(2);
    expect(count('/api/templates/x')).toBe(1);

    current = { ...base, template_name: 'y' };
    templateFails = true;
    live.handler({ type: 'server.updated' });
    await vi.waitFor(() => expect(count('/api/templates/y')).toBe(1));

    templateFails = false;
    live.handler({ type: 'resync' });
    await vi.waitFor(() => expect(count('/api/templates/y')).toBe(2));
    live.handler({ type: 'resync' });
    await tick(20);
    expect(count('/api/templates/y')).toBe(2);
  });

  it('lädt den Standort beim Öffnen und nach einem Umzug, nicht bei Statuswechseln', async () => {
    let current = { ...base };
    api.get.mockImplementation((url: string) => {
      if (url === '/api/orgs/1/servers/5') return Promise.resolve(current);
      if (url.endsWith('/location')) return Promise.resolve({ region_id: 1, region_name: 'R', connect_host: null });
      if (url.endsWith('/migration')) return Promise.resolve({ active: false, step: null, percent: 0 });
      return Promise.reject(new ApiError(404, 'X', 'weg'));
    });
    const location = '/api/orgs/1/servers/5/location';
    renderAt();
    expect(await screen.findByRole('heading', { name: 'Alpha' })).toBeInTheDocument();
    await vi.waitFor(() => expect(count(location)).toBe(1));

    live.handler({ type: 'server.status', data: { status: 'stopped', container_id: 'c5' } } as never);
    live.handler({ type: 'server.status', data: { status: 'running', container_id: 'c5' } } as never);
    await tick(20);
    expect(count(location)).toBe(1);

    live.handler({ type: 'server.migration', data: { step: 'copying', percent: 10 } } as never);
    await tick(20);
    expect(count(location)).toBe(1);

    current = { ...base, container_id: 'c9' };
    live.handler({ type: 'server.migration', data: { step: 'done' } } as never);
    await vi.waitFor(() => expect(count(location)).toBe(2));
  });
});
