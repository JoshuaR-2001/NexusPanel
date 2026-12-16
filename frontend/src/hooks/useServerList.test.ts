import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useServerList } from './useServerList';

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), live: (() => undefined) as (e: { type: string }) => void }));
vi.mock('../api/client', () => ({ api: mocks }));
vi.mock('../context/EventsContext', () => ({
  useLiveTopic: (_topic: string | null, handler: (e: { type: string }) => void) => { mocks.live = handler; },
}));

const server = { id: 7, org_id: 1, name: 's7', status: 'running', cpu_limit: 1, ram_limit_mb: 1024 };

beforeEach(() => {
  mocks.get.mockReset().mockResolvedValue([server]);
  mocks.post.mockReset();
});

describe('useServerList.serverAction', () => {
  it('sperrt den Server, solange die Aktion läuft, und schickt einen Doppelklick nur einmal', async () => {
    let finish: (s: unknown) => void = () => undefined;
    mocks.post.mockReturnValue(new Promise((r) => { finish = r; }));
    const { result } = renderHook(() => useServerList(1));
    await waitFor(() => expect(result.current.loading).toBe(false));

    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = result.current.serverAction(7, 'stop');
      void result.current.serverAction(7, 'stop');
    });
    expect(mocks.post).toHaveBeenCalledTimes(1);
    expect(result.current.busy.has(7)).toBe(true);

    await act(async () => {
      finish({ ...server, status: 'stopped' });
      await first;
    });
    expect(result.current.busy.has(7)).toBe(false);
    expect(result.current.servers[0].status).toBe('stopped');
  });

  it('gibt die Sperre auch nach einem Fehler frei', async () => {
    mocks.post.mockRejectedValue(new Error('409'));
    const { result } = renderHook(() => useServerList(1));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.serverAction(7, 'restart'));
    expect(result.current.busy.has(7)).toBe(false);
    expect(result.current.servers[0].status).toBe('running');
  });
});

describe('useServerList: Abo entzogen', () => {
  it('zeigt die alte Liste nicht weiter, wenn die Org nicht mehr erreichbar ist', async () => {
    const { result } = renderHook(() => useServerList(1));
    await waitFor(() => expect(result.current.servers).toHaveLength(1));

    mocks.get.mockRejectedValue(new Error('403'));
    act(() => mocks.live({ type: 'denied' }));

    expect(result.current.servers).toHaveLength(0);
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(2));
    expect(result.current.servers).toHaveLength(0);
  });
});

describe('useServerList: Ladefehler', () => {
  it('meldet einen Fehler beim ersten Laden statt still eine leere Liste', async () => {
    mocks.get.mockRejectedValue(new Error('502'));
    const { result } = renderHook(() => useServerList(1));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toBe(true);
    expect(result.current.servers).toHaveLength(0);
  });

  it('behält die alte Liste, wenn das Nachladen scheitert, und hebt den Fehler beim nächsten Erfolg auf', async () => {
    const { result } = renderHook(() => useServerList(1));
    await waitFor(() => expect(result.current.servers).toHaveLength(1));
    expect(result.current.error).toBe(false);

    mocks.get.mockRejectedValue(new Error('502'));
    act(() => mocks.live({ type: 'resync' }));
    await waitFor(() => expect(result.current.error).toBe(true));
    expect(result.current.servers).toHaveLength(1);

    mocks.get.mockResolvedValue([server, { ...server, id: 8 }]);
    act(() => result.current.refresh());
    await waitFor(() => expect(result.current.error).toBe(false));
    expect(result.current.servers).toHaveLength(2);
  });
});

describe('useServerList: Seitenleiste und Seite gleichzeitig', () => {
  it('schickt beim Öffnen und beim Nachladen je nur eine Anfrage', async () => {
    const { result } = renderHook(() => [useServerList(1), useServerList(1)]);
    await waitFor(() => expect(result.current[1].servers).toHaveLength(1));
    expect(result.current[0].servers).toHaveLength(1);
    expect(mocks.get).toHaveBeenCalledTimes(1);

    mocks.get.mockResolvedValue([server, { ...server, id: 8 }]);
    act(() => { result.current[0].refresh(); result.current[1].refresh(); });
    await waitFor(() => expect(result.current[0].servers).toHaveLength(2));
    expect(result.current[1].servers).toHaveLength(2);
    expect(mocks.get).toHaveBeenCalledTimes(2);

    // Nach der Antwort ist nichts gemerkt: der nächste Abruf geht wieder raus.
    act(() => result.current[0].refresh());
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(3));
  });
});
