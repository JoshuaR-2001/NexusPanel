import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { EventsProvider, useLiveTopic, type LiveEvent } from './EventsContext';

const ws = vi.hoisted(() => ({ onMessage: (() => undefined) as (e: MessageEvent) => void }));
vi.mock('../hooks/useReconnectingWebSocket', () => ({
  useReconnectingWebSocket: (opts: { onMessage: (e: MessageEvent) => void }) => {
    ws.onMessage = opts.onMessage;
    return { connected: false, givenUp: false, send: () => true };
  },
}));

function Sub({ topic, onEvent }: { topic: string; onEvent: (e: LiveEvent) => void }) {
  useLiveTopic(topic, onEvent);
  return null;
}

describe('EventsContext: denied', () => {
  it('reicht ein entzogenes Abo nur an die Handler dieses Topics weiter', () => {
    const server = vi.fn();
    const other = vi.fn();
    render(
      <EventsProvider>
        <Sub topic="server:5" onEvent={server} />
        <Sub topic="org:1" onEvent={other} />
      </EventsProvider>,
    );

    ws.onMessage(new MessageEvent('message', { data: JSON.stringify({ type: 'denied', topic: 'server:5' }) }));
    ws.onMessage(new MessageEvent('message', { data: JSON.stringify({ type: 'ping' }) }));

    expect(server).toHaveBeenCalledTimes(1);
    expect(server).toHaveBeenCalledWith({ topic: 'server:5', type: 'denied', at: '', data: {} });
    expect(other).not.toHaveBeenCalled();
  });
});
