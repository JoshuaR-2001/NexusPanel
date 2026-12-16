import { describe, expect, it } from 'vitest';
import { SERVER_STATUS, serverActions, statusInfo } from './serverStatus';

describe('serverStatus', () => {
  it('sperrt Start/Stopp/Neustart in den Zwischenzuständen', () => {
    expect(serverActions('stopping')).toEqual({ start: false, restart: false, stop: false });
    expect(serverActions('restarting')).toEqual({ start: false, restart: false, stop: false });
    expect(serverActions('starting')).toEqual({ start: false, restart: false, stop: true });
    expect(serverActions('running')).toEqual({ start: false, restart: true, stop: true });
    expect(serverActions('stopped')).toEqual({ start: true, restart: false, stop: false });
    expect(serverActions('migrating')).toEqual({ start: false, restart: false, stop: false });
    expect(serverActions('unreachable')).toEqual({ start: false, restart: false, stop: false });
  });

  it('beschriftet jeden Zustand deutsch und fällt bei Unbekanntem auf den Rohwert zurück', () => {
    expect(statusInfo('stopping').label).toBe('Stoppt…');
    expect(statusInfo('migrating')).toBe(SERVER_STATUS.migrating);
    expect(statusInfo('unreachable').label).toBe('Nicht erreichbar');
    expect(statusInfo('neu').label).toBe('neu');
  });
});
