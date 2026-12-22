import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQqBinding } from '@/components/settings/notification/qqBinding';

const mock = vi.hoisted(() => ({
  desktop: false, invoke: vi.fn(), post: vi.fn(), update: vi.fn(),
  listeners: new Set<() => void>(),
  configs: [] as { id: string }[], locked: false,
}));
vi.mock('@/utils/paths', () => ({ isTauri: () => mock.desktop }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: mock.invoke }));
vi.mock('@/utils/backendApi', () => ({ apiPost: mock.post }));
vi.mock('@/services/wsService', () => ({}));
vi.mock('@/utils/backendEvent', () => ({}));
vi.mock('@/stores/appStore', () => ({
  useAppStore: {
    getState: () => ({
      externalNotification: { configs: mock.configs },
      lockedSecrets: mock.locked ? [{}] : [],
      updateExternalNotificationConfig: mock.update,
    }),
    subscribe(fn: () => void) {
      mock.listeners.add(fn);
      return () => mock.listeners.delete(fn);
    },
  },
}));

const draft = (id: string) => ({ id, type: 'qqBot' as const, appId: '', appSecret: '', userOpenid: '' });
const a = draft('a'), b = draft('b');
const qr = { sessionId: 'one', qrImage: 'qr', qrUrl: 'url' };
const bound = { state: 'bound', appId: 'app', appSecret: 'fake', userOpenid: 'recipient' };
const tick = () => vi.advanceTimersByTimeAsync(2500);

it('exposes the HTTP status separately from a failed Web response body', async () => {
  const { apiPost } = await vi.importActual<typeof import('@/utils/backendApi')>('@/utils/backendApi');
  vi.stubGlobal('window', { location: new URL('http://localhost') });
  vi.stubGlobal('fetch', vi.fn(async () => new Response('private-response', { status: 502 })));
  try {
    await expect(apiPost('/notifications/qq/start')).rejects.toMatchObject({ status: 502 });
  } finally {
    vi.unstubAllGlobals();
  }
});

describe.each(['desktop', 'web'])('%s QQ binding', transport => {
  const desktop = transport === 'desktop';
  const request = desktop ? mock.invoke : mock.post;
  const show = vi.fn();
  const binding = createQqBinding(show, vi.fn());
  beforeEach(() => {
    vi.useFakeTimers();
    vi.resetAllMocks();
    mock.desktop = desktop;
    mock.configs = [a, b];
    mock.locked = false;
  });
  afterEach(() => {
    binding.stop();
    expect(mock.listeners.size).toBe(0);
    vi.useRealTimers();
  });

  it('rejects late creation and only fills the new card once', async () => {
    const first = Promise.withResolvers<typeof qr>();
    request.mockReturnValueOnce(first.promise).mockResolvedValueOnce(qr).mockResolvedValueOnce(bound);
    const late = binding.start(a);
    await binding.start(b);
    first.resolve({ ...qr, sessionId: 'old' });
    await late;
    await tick();
    await tick();
    expect(request).toHaveBeenLastCalledWith(desktop ? 'qq_bind_poll' : '/notifications/qq/poll', { sessionId: 'one' });
    expect(mock.update).toHaveBeenCalledTimes(1);
    expect(mock.update).toHaveBeenCalledWith('b', expect.objectContaining({ appId: 'app' }));
  });

  it.each(['retry', 'delete', 'reorder', 'replace', 'lock', 'unmount'])('drops a late poll after %s', async action => {
    const result = Promise.withResolvers<typeof bound>();
    request.mockResolvedValueOnce(qr).mockReturnValueOnce(result.promise).mockResolvedValueOnce(qr);
    await binding.start(b);
    await tick();
    if (action === 'retry') await binding.start(b);
    if (action === 'delete') mock.configs = [b];
    if (action === 'reorder') mock.configs = [b, a];
    if (action === 'replace') mock.configs = [a, draft('b')];
    if (action === 'lock') mock.locked = true;
    if (action === 'unmount') binding.stop();
    mock.listeners.forEach(fn => fn());
    result.resolve(bound);
    await result.promise;
    expect(mock.update).not.toHaveBeenCalled();
  });

  it('cancels a pending start on collapse', async () => {
    request.mockResolvedValueOnce(qr);
    const pending = binding.start(a);
    binding.stop('a');
    await pending;
    await tick();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['请求超时，请检查网络后重试。', '请求超时，请检查网络后重试。'],
    [new Error('Connection failed'), 'Connection failed'],
    [Object.assign(new Error('private-response'), { status: 502 }), 'HTTP 502'],
    [new Error('  '), undefined],
    [new SyntaxError('private-response is not JSON'), undefined],
    [{ appSecret: 'private-response' }, undefined],
  ] as const)('reports a safe start failure (%#)', async (error, message) => {
    request.mockRejectedValueOnce(error);
    await binding.start(a);
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({ phase: 'error', message }));
    expect(mock.listeners.size).toBe(0);
  });

  it('keeps the last poll failure after three consecutive attempts and stops', async () => {
    request.mockResolvedValueOnce(qr)
      .mockRejectedValueOnce(new Error('first'))
      .mockRejectedValueOnce(new Error('second'))
      .mockRejectedValue(Object.assign(new Error('private-response'), { status: 403 }));
    await binding.start(a);
    await tick();
    await tick();
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({ phase: 'waiting' }));
    await tick();
    expect(request).toHaveBeenCalledTimes(4);
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({
      phase: 'error', message: 'HTTP 403', qrImage: '', qrUrl: '',
    }));
    expect(vi.getTimerCount()).toBe(0);
  });

  it('ignores a late start failure without replacing the next QR code', async () => {
    const first = Promise.withResolvers<typeof qr>();
    request.mockReturnValueOnce(first.promise).mockResolvedValueOnce(qr);
    const old = binding.start(a);
    await binding.start(b);
    first.reject(new Error('stale'));
    await old;
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'b', phase: 'waiting' }));
  });

  it.each([{ format: 'markdown' }, { enabled: false }])('explains interrupted scanning after a preference change (%#)', async change => {
    const result = Promise.withResolvers<typeof bound>();
    request.mockResolvedValueOnce(qr).mockReturnValueOnce(result.promise);
    await binding.start(a);
    await tick();
    mock.configs = [{ ...a, ...change }, b];
    mock.listeners.forEach(fn => fn());
    mock.configs = [a, b]; // Even restoring the same object cannot revive its pending poll.
    result.resolve(bound);
    await result.promise;
    expect(show).toHaveBeenLastCalledWith(expect.objectContaining({
      id: 'a', phase: 'changed', qrImage: '', qrUrl: '',
    }));
    expect(mock.update).not.toHaveBeenCalled();
    expect(mock.listeners.size).toBe(0);
  });
});
