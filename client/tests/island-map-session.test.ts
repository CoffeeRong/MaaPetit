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

import { createRouteReviewer } from '@/island/useRouteReview';
import { handleRouteCommand, stopActiveRoute } from '@/services/islandRouteService';
import { waitForCtrlResult, waitForResResult, TaskResultWaitAbortedError } from '@/components/connection/callbackCache';

const route: Itinerary = {
  island_id: 'test', map_revision: 'r1', overrides_revision: 2, start: null,
  goals: [{ x: 8, y: 16 }, { x: 50, y: 70 }], passes: 1, return_to_start: false, prefer_stairs: false,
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

describe('offline route review', () => {
  const single = { ...route, goals: [route.goals[0]], start: { x: 4, y: 10 } };

  it('runs only the newest edit after an in-flight review without retrying a stale landing', async () => {
    const submit = createRouteReviewer();
    let entered!: () => void;
    let finish!: (err: string) => void;
    const started = new Promise<void>((resolve) => { entered = resolve; });
    mock.invoke.mockImplementationOnce(() => new Promise((_, reject) => {
      finish = reject;
      entered();
    }));
    const stale = vi.fn();
    const cancel = submit(single, stale);
    await started;
    cancel();
    const superseded = submit(route, stale);
    superseded();
    const last = { ...route, goals: [route.goals[1]] };
    mock.invoke.mockResolvedValueOnce({ goals: last.goals });
    const done = new Promise((resolve) => submit(last, resolve));
    expect(mock.invoke).toHaveBeenCalledTimes(1);
    finish('NoPath');
    expect(await done).toEqual({ request: last, preview: { goals: last.goals } });
    expect(stale).not.toHaveBeenCalled();
    expect(mock.invoke.mock.calls.map(([, args]) => args.route)).toEqual([single, last]);
  });

  it.each(['NoPath', 'UnsupportedStart', 'goal_unreachable', 'ArrivalUnconfirmed'])(
    'keeps only the landing from a single %s response', async (error) => {
    mock.invoke.mockResolvedValueOnce({ goals: single.goals, routeError: error });
    const submit = createRouteReviewer();
    const result = await new Promise((resolve) => submit(single, resolve));
    expect(result).toEqual({ request: single, preview: { goals: single.goals }, error });
    expect(mock.invoke).toHaveBeenCalledTimes(1);
    expect(mock.invoke).toHaveBeenLastCalledWith('preview_island_route', { route: single });
  });

  it.each(['MapChanged', 'Unknown', 'NoPath'])('never turns a malformed %s response into a plan', async (routeError) => {
    mock.invoke.mockResolvedValueOnce({ goals: single.goals, start: single.start, path: [], routeError });
    const result = await new Promise((resolve) => createRouteReviewer()(single, resolve));
    expect(result).toEqual({ request: single, error: 'InvalidRoute' });
  });

  it.each(['MapChanged', 'PlannerBusy', 'PlannerUnavailable'])('does not repeat a %s failure', async (error) => {
    mock.invoke.mockRejectedValueOnce(error);
    const submit = createRouteReviewer();
    const result = await new Promise((resolve) => submit(single, resolve));
    expect(result).toEqual({ request: single, error });
    expect(mock.invoke).toHaveBeenCalledTimes(1);
  });
});

describe('desktop route ownership', () => {
  it.each([
    ['valid', 'located'], ['expired', 'failed'], ['changed', 'failed'], ['wrong session', 'failed'],
    ['missing pose', 'failed'], ['wrong action', 'failed'],
  ] as const)('checks the %s origin receipt without starting navigation', async (scenario, expected) => {
    const final = untilState(expected);
    mock.start.mockImplementation(async (task: NavLaunch) => {
      await task.publish();
      mock.invoke.mockResolvedValue({
        ...route, seq: 1, session_id: scenario === 'wrong session' ? 'other' : task.session,
        done: 0, skipped: 0, remaining: 0, state: scenario === 'wrong action' ? 'arrived' : 'located',
        overrides_revision: scenario === 'changed' ? 3 : 2,
        player: scenario === 'missing pose' ? null : { x: 120, y: 120 },
        observed_at_ms: scenario === 'expired' ? Date.now() - 31_000 : Date.now(),
      });
      task.finished('succeeded');
    });
    handleRouteCommand({ action: 'locate', route });
    expect(await final).toMatchObject({ state: expected, locate_only: true });
    expect(mock.start).toHaveBeenCalledTimes(1);
    expect(mock.start).toHaveBeenCalledWith(expect.objectContaining({ locateOnly: true, legacy: false }));
    expect(mock.invoke).toHaveBeenCalledWith('publish_island_route', expect.objectContaining({
      action: 'locate', cursor: 0, route,
    }));
  });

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
