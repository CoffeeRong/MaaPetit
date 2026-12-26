import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Itinerary, RouteStatus } from '@/island/islandRoute';
import type { NavLaunch } from '@/services/minimapNavService';

const mock = vi.hoisted(() => ({
  start: vi.fn(), stop: vi.fn(), invoke: vi.fn(), emit: vi.fn(), error: vi.fn(),
}));
vi.mock('@/services/minimapNavService', () => ({
  startMinimapNavigation: mock.start,
  stopMinimapNavigation: mock.stop,
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: mock.invoke }));
vi.mock('@tauri-apps/api/event', () => ({ emit: mock.emit }));
vi.mock('sonner', () => ({ toast: { error: mock.error } }));
vi.mock('@/services/maaService', () => ({ maaService: { onCallback: async () => () => {} } }));

import { handleRouteCommand, stopActiveRoute } from '@/services/islandRouteService';
import { waitForCtrlResult, waitForResResult, TaskResultWaitAbortedError } from '@/components/connection/callbackCache';

const route: Itinerary = {
  island_id: 'test', map_revision: 'r1', overrides_revision: 2, start: null,
  goals: [{ x: 8, y: 16 }, { x: 50, y: 70 }], passes: 1, return_to_start: false,
};

function untilState(wanted: RouteStatus['state']) {
  return new Promise<RouteStatus>((resolve) => {
    mock.emit.mockImplementation(async (_event: string, data: RouteStatus) => {
      if (data.state === wanted) resolve(data);
    });
  });
}

function run(outcome: 'succeeded' | 'failed', overrides: Partial<RouteStatus> | null) {
  const final = untilState(outcome === 'succeeded' && overrides?.state === 'arrived' && !overrides?.map_revision
    && !overrides?.remaining ? 'arrived' : 'failed');
  mock.start.mockImplementation(async (task: NavLaunch) => {
    await task.publish();
    mock.invoke.mockResolvedValue(overrides && {
      ...route, seq: 1, session_id: task.session, done: 2, skipped: 0, remaining: 0, ...overrides,
    });
    task.finished(outcome);
  });
  handleRouteCommand({ action: 'start', route });
  return final;
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.invoke.mockResolvedValue(1);
});

describe('desktop route ownership', () => {
  it('requires the final agent receipt even when the framework succeeded', async () => {
    const status = await run('succeeded', null);
    expect(status.reason).toBe('MissingReceipt');
  });

  it('rejects an unrelated or unfinished execution', async () => {
    expect((await run('succeeded', { state: 'arrived', map_revision: 'another' })).reason).toBe('StaleRequest');
    expect((await run('succeeded', { state: 'arrived', remaining: 1 })).reason).toBe('StaleRequest');
    expect((await run('failed', { state: 'failed', reason: 'NoPath' })).reason).toBe('NoPath');
  });

  it('reports arrival only for the requested session and completed goals', async () => {
    const result = await run('succeeded', { state: 'arrived' });
    expect(result).toMatchObject({ state: 'arrived', remaining: 0, done: 2 });
  });

  it('does not forward a stale or foreign command and stops an in-flight run once', async () => {
    const running = untilState('running');
    mock.start.mockImplementation((task: NavLaunch) => new Promise<void>((finish) => {
      mock.stop.mockImplementation(() => { task.finished('stopped'); finish(); });
      mock.invoke.mockResolvedValue({
        ...route, seq: 1, session_id: task.session, done: 1, skipped: 0, remaining: 1, state: 'running',
      });
      task.accepted();
    }));
    handleRouteCommand({ action: 'start', route });
    const { session_id: session } = await running;
    handleRouteCommand({ action: 'start', route });
    expect(mock.start).toHaveBeenCalledTimes(1);
    expect(mock.error).toHaveBeenCalledTimes(1);
    handleRouteCommand({ action: 'replace', session, route: { ...route, island_id: 'other' }, cursor: 1 });
    expect(mock.emit.mock.calls.at(-1)?.[1].reason).toBe('MapChanged');
    handleRouteCommand({ action: 'skip', session, cursor: 0 });
    expect(mock.emit.mock.calls.at(-1)?.[1].reason).toBe('WaypointChanged');
    expect(mock.invoke).not.toHaveBeenCalledWith('publish_island_route', expect.anything());
    handleRouteCommand({ action: 'stop', session: 'previous', cursor: 0 });
    expect(mock.stop).not.toHaveBeenCalled();
    const stopped = untilState('stopped');
    stopActiveRoute();
    stopActiveRoute();
    await stopped;
    expect(mock.stop).toHaveBeenCalledTimes(1);
  });

  it.each([waitForCtrlResult, waitForResResult])('releases a pending connection or resource waiter on stop', async (wait) => {
    const abort = new AbortController();
    const result = wait(19, 60000, abort.signal);
    abort.abort();
    await expect(result).rejects.toBeInstanceOf(TaskResultWaitAbortedError);
    await expect(wait(20, 60000, abort.signal)).rejects.toBeInstanceOf(TaskResultWaitAbortedError);
  });
});
