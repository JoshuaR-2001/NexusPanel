import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useVisibleInterval } from './useVisibleInterval';

let state: DocumentVisibilityState = 'visible';

function setVisibility(v: DocumentVisibilityState) {
  state = v;
  document.dispatchEvent(new Event('visibilitychange'));
}

beforeEach(() => {
  vi.useFakeTimers();
  state = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => state);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('useVisibleInterval', () => {
  it('ruft im sichtbaren Tab je Takt ab', () => {
    const fn = vi.fn();
    renderHook(() => useVisibleInterval(fn, 1000));
    vi.advanceTimersByTime(3000);
    expect(fn).toHaveBeenCalledTimes(3);
  });

  it('ruht im verdeckten Tab und holt beim Zurückkommen genau einmal nach', () => {
    const fn = vi.fn();
    renderHook(() => useVisibleInterval(fn, 1000));
    setVisibility('hidden');
    vi.advanceTimersByTime(10_000);
    expect(fn).not.toHaveBeenCalled();
    setVisibility('visible');
    expect(fn).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1000);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it('kurz verdeckt ohne ausgefallenen Takt: kein Extra-Abruf', () => {
    const fn = vi.fn();
    renderHook(() => useVisibleInterval(fn, 1000));
    setVisibility('hidden');
    vi.advanceTimersByTime(500);
    setVisibility('visible');
    expect(fn).not.toHaveBeenCalled();
  });

  it('null schaltet ab, Unmount räumt auf', () => {
    const fn = vi.fn();
    const { rerender, unmount } = renderHook(({ ms }) => useVisibleInterval(fn, ms), {
      initialProps: { ms: null as number | null },
    });
    vi.advanceTimersByTime(5000);
    expect(fn).not.toHaveBeenCalled();
    rerender({ ms: 1000 });
    vi.advanceTimersByTime(1000);
    expect(fn).toHaveBeenCalledTimes(1);
    unmount();
    setVisibility('hidden');
    vi.advanceTimersByTime(5000);
    setVisibility('visible');
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
