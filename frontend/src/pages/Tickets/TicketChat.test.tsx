import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { TicketChat } from './TicketChat';
import type { LiveEvent } from '../../context/EventsContext';

const get = vi.fn();
const post = vi.fn();
vi.mock('../../api/client', () => ({
  api: {
    get: (url: string) => get(url),
    post: (url: string, data: unknown) => post(url, data),
  },
}));

let handler: ((event: LiveEvent) => void) | null = null;
vi.mock('../../context/EventsContext', () => ({
  useLiveTopic: (_t: string | null, h: (event: LiveEvent) => void) => {
    handler = h;
  },
}));
vi.mock('../../utils/auth', () => ({ getCurrentUserId: () => 5 }));

const kommentar = (id: number, content: string) => ({
  id, ticket_id: 3, user_id: 5, username: 'anna', content, is_admin: false,
  created_at: '2026-12-03T12:00:00Z',
});

describe('TicketChat', () => {
  it('hängt den eigenen Beitrag aus der Antwort an, ohne die Liste neu zu laden', async () => {
    Element.prototype.scrollIntoView = vi.fn();
    get.mockResolvedValue([kommentar(1, 'alt')]);
    post.mockResolvedValue(kommentar(2, 'neu'));
    const onNewComment = vi.fn();
    render(<TicketChat ticketId={3} isSuperAdmin={false} onNewComment={onNewComment} />);
    await act(async () => { await Promise.resolve(); });
    expect(get).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByPlaceholderText(/Kommentar schreiben/), { target: { value: 'neu' } });
    await act(async () => { fireEvent.keyDown(screen.getByPlaceholderText(/Kommentar schreiben/), { key: 'Enter' }); });

    expect(post).toHaveBeenCalledWith('/api/tickets/3/comments', { content: 'neu' });
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByText('neu')).toBeTruthy();
    expect(onNewComment).toHaveBeenCalledTimes(1);

    // Das Ereignis zum eigenen Beitrag kommt danach — keine Dopplung.
    await act(async () => {
      handler!({ topic: 'ticket:3', type: 'ticket.message', at: '', data: kommentar(2, 'neu') });
    });
    expect(screen.getAllByText('neu')).toHaveLength(1);
    expect(get).toHaveBeenCalledTimes(1);
  });
});
