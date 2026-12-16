import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import McModsTab from './McModsTab';

const get = vi.fn();
vi.mock('../../../api/client', () => ({
  api: { get: (url: string, opts?: unknown) => get(url, opts) },
  showToast: vi.fn(),
}));

const base = '/api/orgs/1/servers/7/minecraft';
const info = (supported: boolean) => ({
  type: supported ? 'PAPER' : 'VANILLA', game_version: '1.21', supported,
  kind: supported ? 'plugin' : null, folder: supported ? '/data/plugins' : null,
  modpack: { source: null }, runtime: {},
});
const mod = { filename: 'a.jar', source: 'upload', title: 'Alpha', project_id: null,
  version_id: null, installed_by: null, installed_at: null };

afterEach(() => get.mockReset());

describe('McModsTab', () => {
  it('fragt die Mod-Liste gleichzeitig mit der Info an', async () => {
    let infoFertig: (v: unknown) => void = () => {};
    get.mockImplementation((url: string) => {
      if (url === `${base}/info`) return new Promise((r) => { infoFertig = r; });
      return Promise.resolve({ mods: [mod] });
    });
    render(<McModsTab orgId="1" serverId="7" />);
    // Info ist noch offen, die Mod-Liste ist trotzdem schon unterwegs (still).
    expect(get).toHaveBeenCalledWith(`${base}/mods`, { silent: true });
    infoFertig(info(true));
    expect(await screen.findByText('a.jar', { exact: false })).toBeTruthy();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('wiederholt die Mod-Liste mit Meldung, wenn der stille Abruf scheitert', async () => {
    let versuch = 0;
    get.mockImplementation((url: string) => {
      if (url === `${base}/info`) return Promise.resolve(info(true));
      versuch += 1;
      return versuch === 1 ? Promise.reject(new Error('weg')) : Promise.resolve({ mods: [mod] });
    });
    render(<McModsTab orgId="1" serverId="7" />);
    expect(await screen.findByText('a.jar', { exact: false })).toBeTruthy();
    expect(get).toHaveBeenLastCalledWith(`${base}/mods`, undefined);
  });

  it('ohne Mod-Unterstützung keine zweite Anfrage und keine Liste', async () => {
    get.mockImplementation((url: string) =>
      url === `${base}/info` ? Promise.resolve(info(false)) : Promise.reject(new Error('400')));
    render(<McModsTab orgId="1" serverId="7" />);
    await waitFor(() => expect(screen.queryByText(/Laden/)).toBeNull());
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('a.jar', { exact: false })).toBeNull();
  });
});
