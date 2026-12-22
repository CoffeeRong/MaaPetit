import { afterEach, expect, it, vi } from 'vitest';
import { apiPost, apiPut } from '../src/utils/backendApi';
import { carriesCredentials, localManagement } from '../src/utils/credentialTransport';

afterEach(() => vi.unstubAllGlobals());

it('blocks sensitive posts before the network, even when a LAN host has an HTTPS proxy', async () => {
  const network = vi.fn();
  vi.stubGlobal('fetch', network);
  for (const host of ['http://192.0.2.1', 'https://remote.example', 'http://localhost.example']) {
    vi.stubGlobal('window', { location: new URL(host) });
    for (const path of ['/credentials/set', '/credentials/remove', '/sessions/revoke', '/updates/proxy', '/updates/proxy?source=ui', '/notifications/test', '/notifications/qq/start']) {
      await expect(apiPost(path, { value: 'fixture' })).rejects.toMatchObject({ status: 403 });
    }
    await expect(apiPut('/config?v=1', { config: { settings: { externalNotification: {
      configs: [{ type: 'customWebhook', url: 'fixture' }],
    } } } })).rejects.toMatchObject({ status: 403 });
  }
  expect(network).not.toHaveBeenCalled();
});

it('allows paired metadata and distinguishes all loopback forms', () => {
  for (const host of ['localhost', '127.0.0.1', '[::1]']) {
    vi.stubGlobal('window', { location: new URL('http://' + host) });
    expect(localManagement()).toBe(true);
  }
  expect(localManagement({ protocol: 'http:', hostname: '::1' } as Location)).toBe(true);
  expect(carriesCredentials({ externalNotification: { configs: [
    null, { id: 'a', type: 'qqBot', enabled: true, appSecret: '', format: 'text' },
  ] } })).toBe(false);
  expect(carriesCredentials({ externalNotification: { configs: [{ futureKey: 'fixture' }] } })).toBe(true);
  expect(carriesCredentials({ instances: [{ tasks: [{ encryptedValues: { x: 'fixture' } }] }] })).toBe(true);
  expect(carriesCredentials({ instances: [{ preAction: { args: '--token=fixture' } }] })).toBe(true);
  expect(carriesCredentials({ instances: [{ preActions: [{ args: '--token=fixture' }] }] })).toBe(true);
  expect(carriesCredentials({ settings: { other: { args: 'harmless' } } })).toBe(false);
});
