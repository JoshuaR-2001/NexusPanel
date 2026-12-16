import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import OrgSettings from './OrgSettings';

const get = vi.fn();
vi.mock('../../api/client', () => ({
  api: { get: (url: string) => get(url) },
  showToast: vi.fn(),
}));
vi.mock('../../context/OrgContext', () => ({
  useOrg: () => ({ currentOrg: { id: 3, name: 'Org', max_cpu_cores: 4, max_ram_mb: 8192, max_containers: 5 } }),
}));
vi.mock('./DiscordSection', () => ({ default: () => null }));

const mitglied = (user_id: number, role: string) => ({
  id: user_id, user_id, org_id: 3, role, is_owner: role === 'owner', username: `u${user_id}`,
});

function antworten(eigeneRolle: string) {
  get.mockImplementation((url: string) => {
    if (url === '/api/profile') return Promise.resolve({ id: 9, global_role: 'user' });
    if (url.endsWith('/members')) return Promise.resolve([mitglied(1, 'owner'), mitglied(9, eigeneRolle)]);
    return Promise.resolve([]);
  });
}

afterEach(() => get.mockReset());

describe('OrgSettings', () => {
  it('lädt das Profil einmal und erkennt die eigene Admin-Mitgliedschaft', async () => {
    antworten('admin');
    render(<OrgSettings />);
    expect(await screen.findByText('Einladen')).toBeTruthy();
    expect(get.mock.calls.filter(([url]) => url === '/api/profile')).toHaveLength(1);
  });

  it('einfaches Mitglied darf nicht einladen', async () => {
    antworten('member');
    render(<OrgSettings />);
    expect(await screen.findByText('u9')).toBeTruthy();
    expect(screen.queryByText('Einladen')).toBeNull();
  });
});
