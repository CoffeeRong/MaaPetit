import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadConfig } from '@/services/configService';
import { commitConfig, importHostConfig, query } from '@/services/hostClient';
import { getCredentialStatus, setCredential, deleteCredential } from '@/services/credentialService';

import { classifyWebHeartbeat } from '@/utils/webHeartbeat';
import enUS from '@/i18n/locales/en-US';
import jaJP from '@/i18n/locales/ja-JP';
import koKR from '@/i18n/locales/ko-KR';
import viVN from '@/i18n/locales/vi-VN';
import zhCN from '@/i18n/locales/zh-CN';
import zhTW from '@/i18n/locales/zh-TW';

const host = vi.hoisted(() => ({ desktop: false, invoke: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: host.invoke }));
vi.mock('@/utils/paths', () => ({ isTauri: () => host.desktop }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe.each([true, false])('host client with desktop=%s', desktop => {
  function connect(...responses: unknown[]) {
    host.desktop = desktop;
    vi.stubGlobal('window', { location: new URL('http://localhost') });
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    for (const value of responses) {
      if (desktop) host.invoke.mockResolvedValueOnce(value);
      else fetch.mockResolvedValueOnce(Response.json(value));
    }
    return fetch;
  }

  it('preserves config validation errors across both transports', async () => {
    const error = { kind: 'invalid', detail: 'mixedKeyRejected' };
    const fetch = connect();
    if (desktop) host.invoke.mockRejectedValueOnce(error);
    else fetch.mockResolvedValueOnce(Response.json(error, { status: 422 }));
    await expect(commitConfig({ revision: 5 })).rejects.toMatchObject({ detail: error.detail });
  });

  it('returns the status of the exact saved revision', async () => {
    const receipt = { revision: 6, lockedSecrets: [], storeError: null };
    connect(receipt);
    expect(await commitConfig({ revision: 5 })).toEqual(receipt);
  });

  it('imports the same portable view using the accepted base revision', async () => {
    const config = { version: '1.0', settings: {}, instances: [] };
    const snapshot = { revision: 5, config };
    const fetch = connect(snapshot, desktop ? 6 : { revision: 6 });
    const payload = await query<typeof snapshot>('read_config', '/config');
    expect(await importHostConfig(payload)).toBe(6);
    if (desktop) {
      expect(host.invoke).toHaveBeenLastCalledWith('config_import', { payload: snapshot });
      expect(fetch).not.toHaveBeenCalled();
    } else {
      expect(fetch).toHaveBeenLastCalledWith('/api/config', expect.objectContaining({
        method: 'PUT', body: JSON.stringify(snapshot),
      }));
      expect(host.invoke).not.toHaveBeenCalled();
    }
  });

  it('passes credential values only on replacement and returns status on deletion', async () => {
    const empty = { githubPatConfigured: false };
    const stored = { githubPatConfigured: true, githubPatLast4: 'test' };
    const fetch = connect(empty, stored, empty);
    expect(await getCredentialStatus()).toEqual(empty);
    expect(await setCredential('githubPat', 'fixture-test')).toEqual(stored);
    expect(await deleteCredential('githubPat')).toEqual(empty);
    const calls = desktop ? host.invoke.mock.calls : fetch.mock.calls;
    expect(calls.map(args => JSON.stringify(args).includes('fixture-test'))).toEqual([false, true, false]);
    expect(calls.map(args => args[0])).toEqual(desktop
      ? ['credential_status', 'set_credential', 'delete_credential']
      : ['/api/credentials', '/api/credentials/set', '/api/credentials/remove']);
  });
});

it('distinguishes forbidden heartbeat responses from connection failures', () => {
  expect(classifyWebHeartbeat(403, false, 'text/plain')).toBe('forbidden');
  expect(classifyWebHeartbeat(401, false, 'application/json')).toBe('login');
  expect(classifyWebHeartbeat(200, true, 'application/json')).toBe('ready');
  expect(classifyWebHeartbeat(200, true, 'text/html')).toBe('error');
  expect(classifyWebHeartbeat(502, false, 'text/plain')).toBe('error');
});

it('provides a forbidden-origin message in every shipped locale', () => {
  for (const locale of [zhCN, zhTW, enUS, jaJP, koKR, viVN]) {
    expect(locale.webserver.originForbidden.trim()).not.toBe('');
  }
});

describe('configService.loadConfig strict fallback guard', () => {
  beforeEach(() => {
    host.desktop = false;
    vi.stubGlobal('window', { location: new URL('http://localhost') });
    vi.stubGlobal('fetch', async () => { throw new Error('backend unavailable'); });
  });

  it('throws instead of returning the default config when allowFallback is false', async () => {
    await expect(loadConfig('/app', 'MaaPetit', { allowFallback: false })).rejects.toThrow('backend unavailable');
  });

  it('keeps the legacy fallback for startup', async () => {
    const loaded = await loadConfig('/app', 'MaaPetit');
    expect(loaded.config.instances).toEqual([]);
    expect(loaded.lockedSecrets).toEqual([]);
  });
});
