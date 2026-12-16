import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import StatsTab from './StatsTab';
import type { LiveEvent } from '../../../context/EventsContext';

const get = vi.fn();
vi.mock('../../../api/client', () => ({ api: { get: (url: string) => get(url) } }));

let handler: ((event: LiveEvent) => void) | null = null;
vi.mock('../../../context/EventsContext', () => ({
  useLiveTopic: (_t: string | null, h: (event: LiveEvent) => void) => { handler = h; },
}));

vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });

const MIN = 60_000;
const T0 = 1_800_000_000_000;
const stats = { cpu_percent: 10, cpu_cores: 0.4, cpu_limit: 4, memory_usage_mb: 500, memory_limit_mb: 2048, status: 'running' };
const punkt = (t: number) => ({ t, cpu_percent: 10, memory_usage_mb: 500 });
const live = (t: number): LiveEvent => ({ topic: 'server:7', type: 'server.stats', at: '', data: { ...stats, t } });

afterEach(() => get.mockReset());

describe('StatsTab', () => {
  it('zeigt beim Öffnen den Verlauf des Backends und hält ihn auf 30 Minuten', async () => {
    get.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith('/stats/history') ? [punkt(T0), punkt(T0 + 10 * MIN), punkt(T0 + 20 * MIN)] : stats),
    );
    render(<StatsTab orgId="1" serverId="7" />);
    await act(async () => {});
    expect(get).toHaveBeenCalledWith('/api/orgs/1/servers/7/stats/history');
    expect(screen.getAllByText('vor 20 Min.')).toHaveLength(2);

    // Derselbe Messpunkt noch einmal als Live-Ereignis: keine Dopplung.
    await act(async () => { handler!(live(T0 + 20 * MIN)); });
    expect(document.querySelector('polyline')!.getAttribute('points')!.split(' ')).toHaveLength(3);

    // Neuer Punkt: das Fenster wandert, der älteste Punkt (vor 35 Min.) fällt heraus.
    await act(async () => { handler!(live(T0 + 35 * MIN)); });
    expect(screen.getAllByText('vor 25 Min.')).toHaveLength(2);
  });
});
