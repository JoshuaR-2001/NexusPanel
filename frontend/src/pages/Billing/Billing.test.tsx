import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import Billing from './Billing';

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../api/client', () => ({ api, showToast: vi.fn() }));
vi.mock('../../context/OrgContext', () => ({
  useOrg: () => ({ currentOrg: { id: 4, name: 'Firma', billing_enabled: true } }),
}));

const rec = (t: string) => ({ recorded_at: t, cpu_cores_used: 1, ram_mb_used: 512, container_count: 2 });

describe('Billing', () => {
  it('lädt für die Tabelle nur die jüngsten 50, den ganzen Zeitraum erst beim CSV-Export', async () => {
    const alle = [rec('2026-12-01T00:00:00Z'), rec('2026-12-01T00:05:00Z')];
    api.get.mockImplementation((path: string) => {
      if (path.includes('/usage')) return Promise.resolve(path.includes('limit=') ? alle.slice(-1) : alle);
      if (path.includes('/invoices')) return Promise.resolve([]);
      return Promise.resolve(null);
    });
    const createObjectURL = vi.fn<(blob: Blob) => string>(() => 'blob:x');
    URL.createObjectURL = createObjectURL;
    URL.revokeObjectURL = vi.fn();

    render(<Billing />);
    const knopf = await screen.findByRole('button', { name: /CSV/ });
    await waitFor(() => expect(knopf).not.toBeDisabled());

    const usagePfade = () => api.get.mock.calls.map(([p]) => p as string).filter((p) => p.includes('/usage'));
    expect(usagePfade()).toEqual(['/api/orgs/4/billing/usage?days=7&limit=50']);

    fireEvent.click(knopf);
    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    expect(usagePfade()[1]).toBe('/api/orgs/4/billing/usage?days=7');
    // jsdom-Blob kennt kein .text() -> FileReader
    const csv = await new Promise<string>((ok) => {
      const r = new FileReader();
      r.onload = () => ok(r.result as string);
      r.readAsText(createObjectURL.mock.calls[0][0]);
    });
    // CSV enthält den ganzen Zeitraum, nicht nur die Tabellenzeilen
    expect(csv.trim().split('\n')).toHaveLength(3);
  });
});
