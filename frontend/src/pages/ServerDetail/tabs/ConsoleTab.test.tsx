import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import ConsoleTab from './ConsoleTab';

vi.mock('../../../api/client', () => ({ tryRefresh: vi.fn() }));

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
const terminal = () => document.querySelector('.terminal')!.textContent;

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
  vi.stubGlobal('WebSocket', FakeSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('ConsoleTab', () => {
  it('zeigt die beim Wiederverbinden erneut geschickten Zeilen nicht doppelt', async () => {
    render(<ConsoleTab serverId="s" containerId="c1" running />);
    act(() => { last().open(); last().message('Zeile 1\n'); });
    expect(terminal()).toBe('Zeile 1\n');

    // Verbindung bricht ab, der Hook verbindet neu, der Server schickt den Verlauf noch einmal.
    act(() => last().close(1006));
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    act(() => { last().open(); last().message('Zeile 1\n'); last().message('Zeile 2\n'); });
    expect(terminal()).toBe('Zeile 1\nZeile 2\n');
  });

  it('trennt bei gestopptem Server, zeigt das an und verbindet beim Start neu', () => {
    const { rerender } = render(<ConsoleTab serverId="s" containerId="c1" running />);
    act(() => { last().open(); last().message('alt\n'); });

    rerender(<ConsoleTab serverId="s" containerId="c1" running={false} />);
    expect(last().readyState).toBe(3);
    expect(screen.getByText(/Server gestoppt/)).toBeTruthy();
    expect(terminal()).toBe('alt\n');

    rerender(<ConsoleTab serverId="s" containerId="c1" running />);
    expect(FakeSocket.all).toHaveLength(2);
    act(() => last().open());
    expect(screen.getByText(/Verbunden/)).toBeTruthy();
  });
});
