import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render } from '@testing-library/react';
import { ThemeProvider } from './ThemeContext';

const get = vi.fn();
vi.mock('../api/client', () => ({ api: { get: (url: string) => get(url) } }));
vi.mock('./OrgContext', () => ({ useOrg: () => ({ currentOrg: { id: 1 } }) }));
vi.mock('../utils/auth', () => ({ getCurrentUserId: () => 5 }));

afterEach(() => {
  get.mockReset();
  vi.mocked(localStorage.getItem).mockReset();
  document.documentElement.removeAttribute('style');
});

describe('ThemeProvider', () => {
  it('lädt Mitglieder und Rollen nicht, solange die Rollenfarbe aus ist', async () => {
    render(<ThemeProvider><div /></ThemeProvider>);
    await act(async () => {});
    expect(get).not.toHaveBeenCalled();
  });

  it('lädt und setzt die Rollenfarbe, wenn sie eingeschaltet ist', async () => {
    vi.mocked(localStorage.getItem).mockImplementation((k) => (k === 'roleColorEnabled' ? 'true' : null));
    get.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith('/members') ? [{ user_id: 5, role_id: 9 }] : [{ id: 9, color: '#ff0000' }]),
    );
    render(<ThemeProvider><div /></ThemeProvider>);
    await act(async () => {});
    expect(get.mock.calls.map((c) => c[0])).toEqual(['/api/orgs/1/members', '/api/orgs/1/roles']);
    expect(document.documentElement.style.getPropertyValue('--acc')).toBe('#ff0000');
  });
});
