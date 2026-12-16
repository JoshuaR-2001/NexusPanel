import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import BackupsTab from './BackupsTab';
import type { LiveEvent } from '../../../context/EventsContext';

const get = vi.fn();
const post = vi.fn();
vi.mock('../../../api/client', () => ({
  api: { get: (url: string) => get(url), post: (url: string) => post(url) },
  showToast: vi.fn(),
}));

let handler: ((event: LiveEvent) => void) | null = null;
let topic: string | null = null;
let connected = true;
vi.mock('../../../context/EventsContext', () => ({
  useLiveConnection: () => ({ connected, givenUp: false }),
  useLiveTopic: (t: string | null, h: (event: LiveEvent) => void) => {
    topic = t;
    handler = h;
  },
}));

const backup = (status: string) => ({
  id: 1, server_id: 7, server_name: 's', filename: 'b.tar', size_bytes: 1,
  status, error_message: null, created_at: null, completed_at: null,
});

function antworten(status: string) {
  get.mockImplementation((url: string) =>
    Promise.resolve(url.endsWith('/quota') ? null : [backup(status)]),
  );
}

const event = (type: string): LiveEvent => ({ topic: 'server:7', type, at: '', data: {} });

afterEach(() => {
  get.mockReset();
  post.mockReset();
  connected = true;
  vi.useRealTimers();
});

describe('BackupsTab', () => {
  it('lädt bei backup.updated nach, ohne auf ein laufendes Backup angewiesen zu sein', async () => {
    vi.useFakeTimers();
    antworten('completed');
    render(<BackupsTab orgId="1" serverId="7" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(500); });
    expect(topic).toBe('server:7');
    expect(get).toHaveBeenCalledTimes(2);

    // Ein geplantes Backup läuft an — kein Polling, nur das Ereignis, ohne
    // künstliche Wartezeit.
    antworten('running');
    await act(async () => {
      handler!(event('backup.updated'));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(get).toHaveBeenCalledTimes(4);
    expect(screen.getByText(/läuft|running/i)).toBeTruthy();

    // Fremde Server-Ereignisse lösen kein Nachladen aus.
    await act(async () => {
      handler!(event('server.status'));
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(get).toHaveBeenCalledTimes(4);
  });

  it('lädt nach eigenem Backup nicht zusätzlich nach, wenn das Ereignis kommt', async () => {
    antworten('completed');
    post.mockResolvedValue({ id: 2, status: 'running', filename: 'c.tar' });
    render(<BackupsTab orgId="1" serverId="7" />);
    await act(async () => { await Promise.resolve(); });
    expect(get).toHaveBeenCalledTimes(2);

    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Neues Backup' })); });
    expect(post).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(2);

    // Erst das Ereignis lädt nach — einmal.
    await act(async () => { handler!(event('backup.updated')); });
    expect(get).toHaveBeenCalledTimes(4);
  });

  it('lädt nach eigenem Backup selbst nach, wenn die Live-Verbindung fehlt', async () => {
    connected = false;
    antworten('completed');
    post.mockResolvedValue({ id: 2, status: 'running', filename: 'c.tar' });
    render(<BackupsTab orgId="1" serverId="7" />);
    await act(async () => { await Promise.resolve(); });

    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Neues Backup' })); });
    expect(get).toHaveBeenCalledTimes(4);
  });
});
