import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import ConnectionHint, { HINT_DELAY_MS } from './ConnectionHint';

const conn = vi.hoisted(() => ({ value: { connected: false, givenUp: false } }));
vi.mock('../context/EventsContext', () => ({ useLiveConnection: () => conn.value }));

const TEXT = /verbinde neu/;

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('ConnectionHint', () => {
  it('zeigt den Hinweis erst nach der Wartezeit und blendet ihn beim Verbinden aus', () => {
    conn.value = { connected: false, givenUp: false };
    const { rerender } = render(<ConnectionHint />);
    act(() => vi.advanceTimersByTime(HINT_DELAY_MS - 1));
    expect(screen.queryByText(TEXT)).toBeNull();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByText(TEXT)).toBeInTheDocument();

    conn.value = { connected: true, givenUp: false };
    rerender(<ConnectionHint />);
    expect(screen.queryByText(TEXT)).toBeNull();

    // Nächster Aussetzer wartet wieder, statt sofort zu erscheinen.
    conn.value = { connected: false, givenUp: false };
    rerender(<ConnectionHint />);
    expect(screen.queryByText(TEXT)).toBeNull();
  });

  it('kurzer Aussetzer bleibt unsichtbar', () => {
    conn.value = { connected: false, givenUp: false };
    const { rerender } = render(<ConnectionHint />);
    act(() => vi.advanceTimersByTime(1000));
    conn.value = { connected: true, givenUp: false };
    rerender(<ConnectionHint />);
    act(() => vi.advanceTimersByTime(HINT_DELAY_MS));
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('aufgegeben: sofort Hinweis mit Neu-laden-Knopf', () => {
    conn.value = { connected: false, givenUp: true };
    render(<ConnectionHint />);
    expect(screen.getByRole('button', { name: 'Seite neu laden' })).toBeInTheDocument();
  });
});
