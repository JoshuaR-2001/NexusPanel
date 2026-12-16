import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AdminOrgs from './AdminOrgs';

const get = vi.fn();
vi.mock('../../api/client', () => ({
  api: { get: (url: string) => get(url) },
  showToast: vi.fn(),
}));
vi.mock('../../context/OrgContext', () => ({ useOrg: () => ({ reload: vi.fn() }) }));

const org = (id: number, name: string) => ({
  id, name, slug: name.toLowerCase(), max_cpu_cores: 4, max_ram_mb: 8192, max_containers: 5,
});

afterEach(() => get.mockReset());

describe('AdminOrgs', () => {
  it('holt die Mitglieder aller Orgs mit einem Abruf und zeigt die Owner', async () => {
    get.mockImplementation((url: string) => {
      switch (url) {
        case '/api/users': return Promise.resolve([{ id: 1, username: 'anna' }, { id: 2, username: 'bert' }]);
        case '/api/orgs': return Promise.resolve([org(10, 'Eins'), org(20, 'Zwei')]);
        case '/api/admin/org-members': return Promise.resolve([
          { org_id: 10, user_id: 2, is_owner: false },
          { org_id: 10, user_id: 1, is_owner: true },
          { org_id: 20, user_id: 7, is_owner: true },
        ]);
        case '/api/admin/regions': return Promise.resolve({ regions: [] });
        default: return Promise.reject(new Error(url));
      }
    });
    render(<MemoryRouter><AdminOrgs /></MemoryRouter>);
    expect(await screen.findByText('anna')).toBeTruthy();
    expect(screen.getByText('User #7')).toBeTruthy();
    expect(get.mock.calls.filter(([url]) => /\/api\/orgs\/\d+\/members/.test(url))).toHaveLength(0);
  });
});
