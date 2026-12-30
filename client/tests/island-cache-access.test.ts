import { beforeEach, expect, it, vi } from 'vitest';
import type { TFunction } from 'i18next';
import { prepareTerrainAccess, terrainAccess } from '@/services/islandCacheAccess';

const { invoke, message } = vi.hoisted(() => ({ invoke: vi.fn(), message: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('@tauri-apps/plugin-dialog', () => ({ message }));

const t = ((key: string) => key) as TFunction;
const scan = { taskName: 'island_map_init', optionValues: {} };
const source = (caseName: string) => ({ ...scan, optionValues: { MapSource: { type: 'select' as const, caseName } } });
const update = { taskName: 'island_map_update', optionValues: {} };
beforeEach(() => { vi.resetAllMocks(); });

it('never prompts for unrelated tasks, independent scans or flat import', async () => {
  expect(await prepareTerrainAccess([source('visual'), source('flat'), { ...scan, taskName: 'fish' }], t)).toBe('ready');
  expect(invoke).not.toHaveBeenCalled();
  expect(message).not.toHaveBeenCalled();
});

it.each(['Yes', 'islandMap.cacheAllow'])('records explicit permission once per queue (%s)', async reply => {
  invoke.mockResolvedValueOnce({ cacheAccess: 'ask' }).mockResolvedValue({ cacheAccess: 'allowed' });
  message.mockResolvedValue(reply);
  expect(await prepareTerrainAccess([scan, update], t)).toBe('ready');
  expect(invoke.mock.calls[1][1]).toEqual({ request: { action: 'cacheAccess', decision: 'allowed' } });
  expect(await prepareTerrainAccess([update], t)).toBe('ready');
  expect(message).toHaveBeenCalledTimes(1);
});

it.each(['Cancel', 'islandMap.cacheLater', 'unknown'])('does not decide on dismissal (%s)', async reply => {
  invoke.mockResolvedValue({ cacheAccess: 'ask' });
  message.mockResolvedValue(reply);
  expect(await prepareTerrainAccess([update], t)).toBe('cancelled');
  expect(invoke).toHaveBeenCalledTimes(1);
});

it('remembers refusal, permits preview and blocks cache-only tasks', async () => {
  invoke.mockResolvedValueOnce({ cacheAccess: 'ask' }).mockResolvedValue({ cacheAccess: 'denied' });
  message.mockResolvedValue('islandMap.cacheDeny');
  expect(await prepareTerrainAccess([scan], t)).toBe('ready');
  expect(invoke.mock.calls[1][1].request.decision).toBe('denied');
  for (const kind of ['game_cache', 'flat_cache'])
    expect(await prepareTerrainAccess([source(kind)], t)).toBe('blocked');
  expect(message).toHaveBeenCalledTimes(1);
});

it('rejects missing and stale replies', async () => {
  invoke.mockResolvedValueOnce({}).mockResolvedValueOnce({ cacheAccess: 'allowed' });
  await expect(terrainAccess()).rejects.toThrow('CacheAccessChanged');
  await expect(terrainAccess('denied')).rejects.toThrow('CacheAccessChanged');
});
