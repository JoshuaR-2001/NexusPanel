import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useReconnectingWebSocket } from './useReconnectingWebSocket';

const refresh = vi.hoisted(() => ({ tryRefresh: vi.fn() }));
vi.mock('../api/client', () => refresh);

/** Nachgebildeter WebSocket: der Test bestimmt, wann er auf- und zugeht. */
class FakeSocket {
  static all: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 0;
  onopen: (() => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeSocket.all.push(this);
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  message(data: string) {
    this.onmessage?.({ data });
  }
  close(code = 1000) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.onclose?.({ code });
  }
  send() {}
}

const last = () => FakeSocket.all[FakeSocket.all.length - 1];

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
  refresh.tryRefresh.mockReset();
  vi.stubGlobal('WebSocket', FakeSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('useReconnectingWebSocket', () => {
  it('gibt bei Netzfehlern nie auf — auch nach langer Auszeit kommt die Verbindung zurück', async () => {
    const { result } = renderHook(() => useReconnectingWebSocket({ path: '/ws/events' }));
    act(() => last().open());
    expect(result.current.connected).toBe(true);

    // Backend 10 Minuten weg: jeder Versuch scheitert sofort.
    act(() => last().close(1006));
    for (let i = 0; i < 25; i += 1) {
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      act(() => last().close(1006));
    }
    expect(result.current.givenUp).toBe(false);
    expect(FakeSocket.all.length).toBeGreaterThan(20);

    // Backend wieder da.
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    act(() => last().open());
    expect(result.current.connected).toBe(true);
    expect(result.current.givenUp).toBe(false);
  });

  it('erneuert bei 4001 einmal die Anmeldung und verbindet neu', async () => {
    refresh.tryRefresh.mockResolvedValue(true);
    const { result } = renderHook(() => useReconnectingWebSocket({ path: '/ws/events' }));
    const before = FakeSocket.all.length;
    await act(async () => { last().close(4001); await Promise.resolve(); await Promise.resolve(); });
    expect(refresh.tryRefresh).toHaveBeenCalledTimes(1);
    expect(FakeSocket.all.length).toBe(before + 1);
    act(() => last().open());
    expect(result.current.connected).toBe(true);
  });

  it('gilt erst als verweigert, wenn auch die Erneuerung scheitert', async () => {
    refresh.tryRefresh.mockResolvedValue(false);
    const { result } = renderHook(() => useReconnectingWebSocket({ path: '/ws/events' }));
    await act(async () => { last().close(4001); await Promise.resolve(); await Promise.resolve(); });
    expect(result.current.givenUp).toBe(true);
    const count = FakeSocket.all.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    expect(FakeSocket.all.length).toBe(count);     // kein Dauerfeuer gegen eine Absage
  });

  it('baut eine stumme Verbindung neu auf (Heartbeat bleibt aus)', async () => {
    const { result } = renderHook(() => useReconnectingWebSocket({ path: '/ws/events', idleTimeoutMs: 75_000 }));
    act(() => last().open());
    const first = last();

    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    act(() => first.message('{"type":"ping"}'));            // Lebenszeichen setzt die Uhr zurück
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(result.current.connected).toBe(true);

    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });   // 80 s Stille
    expect(first.readyState).toBe(3);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_500); });
    expect(last()).not.toBe(first);
  });

  it('verbindet sofort neu, wenn der Tab wieder sichtbar oder das Netz zurück ist', async () => {
    renderHook(() => useReconnectingWebSocket({ path: '/ws/events' }));
    act(() => last().open());
    act(() => last().close(1006));
    for (let i = 0; i < 6; i += 1) {
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      act(() => last().close(1006));
    }
    const count = FakeSocket.all.length;        // nächster Versuch erst in 30 s
    act(() => { window.dispatchEvent(new Event('online')); });
    expect(FakeSocket.all.length).toBe(count + 1);
    // Solange ein Versuch läuft, erzeugt ein zweites Signal keine zweite Verbindung.
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(FakeSocket.all.length).toBe(count + 1);
  });

  it('verwirft beim Aufwachen eine offene, aber stumme Verbindung sofort', async () => {
    const { result } = renderHook(() => useReconnectingWebSocket({ path: '/ws/events', idleTimeoutMs: 75_000 }));
    act(() => last().open());
    const first = last();

    // Frisches Lebenszeichen: Aufwachen lässt die Verbindung in Ruhe.
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(last()).toBe(first);

    // Standby: 40 s ohne Nachricht, Socket steht noch auf „offen“.
    await act(async () => { await vi.advanceTimersByTimeAsync(40_000); });
    expect(first.readyState).toBe(1);
    act(() => { window.dispatchEvent(new Event('online')); });
    expect(first.readyState).toBe(3);
    expect(last()).not.toBe(first);              // sofort neu, nicht erst nach 75 s
    expect(result.current.connected).toBe(false);
    act(() => last().open());
    expect(result.current.connected).toBe(true);
    // Zweites Signal direkt danach: keine weitere Verbindung.
    const count = FakeSocket.all.length;
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(FakeSocket.all.length).toBe(count);
  });

  it('lässt Kanäle ohne Heartbeat beim Aufwachen in Ruhe', async () => {
    renderHook(() => useReconnectingWebSocket({ path: '/ws/logs/x' }));
    act(() => last().open());
    const first = last();
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(last()).toBe(first);
    expect(first.readyState).toBe(1);
  });
});
