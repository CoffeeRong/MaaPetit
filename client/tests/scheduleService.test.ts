import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { Instance, SchedulePolicy } from '@/types/interface';

const { state } = vi.hoisted(() => ({
  state: { instances: [] as Instance[], addLog: vi.fn() },
}));

vi.mock('@/stores/appStore', () => ({ useAppStore: { getState: () => state } }));
vi.mock('@/utils', () => ({ loggers: { task: { info: vi.fn(), warn: vi.fn(), error: vi.fn() } } }));

const storageKey = 'mxu_schedule_triggeredSlots';
const minute = 60 * 1000;
const scheduledAt = new Date(2026, 11, 9, 10).getTime();
const slot = 'instance:2026-12-09-10-00';
const contents = new Map<string, string>();
const localStorage = {
  getItem: (key: string) => contents.get(key) ?? null,
  setItem: (key: string, value: string) => contents.set(key, value),
};
const trigger = vi.fn();
let service: typeof import('@/services/scheduleService').scheduleService;
let documentEvents: EventTarget & { visibilityState: DocumentVisibilityState };
let windowEvents: EventTarget;

function policy(overrides: Partial<SchedulePolicy> = {}): SchedulePolicy {
  return {
    id: 'policy',
    name: 'Morning task',
    enabled: true,
    weekdays: [new Date(scheduledAt).getDay()],
    times: ['10:00'],
    ...overrides,
  };
}

function instance(overrides: Partial<Instance> = {}): Instance {
  return { id: 'instance', name: 'Test tab', isRunning: false, schedulePolicies: [policy()], ...overrides } as Instance;
}

function expectOutcome(outcome: string, type = 'warning', instanceId = 'instance') {
  expect(state.addLog).toHaveBeenCalledWith(instanceId, { type, message: 'logs.messages.' + outcome });
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.setSystemTime(scheduledAt);
  vi.resetModules();
  contents.clear();
  trigger.mockReset().mockResolvedValue(true);
  state.addLog.mockReset();
  state.instances = [instance()];

  documentEvents = Object.assign(new EventTarget(), { visibilityState: 'visible' as const });
  windowEvents = new EventTarget();
  vi.stubGlobal('document', documentEvents);
  vi.stubGlobal('window', windowEvents);
  vi.stubGlobal('localStorage', localStorage);

  service = (await import('@/services/scheduleService')).scheduleService;
  service.setTriggerCallback(trigger);
});

afterEach(() => {
  service.stop();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('starts the first matching policy only once per instance and minute', async () => {
  const tab = instance({ schedulePolicies: [policy(), policy({ id: 'other', name: 'Second rule' })] });
  state.instances = [tab];
  await service.check();
  await service.check(scheduledAt + 20_000);

  expect(trigger).toHaveBeenCalledExactlyOnceWith(tab, 'Morning task', '10:00');
  expectOutcome('scheduleStarted', 'success');
  expect(state.addLog).toHaveBeenCalledTimes(1);
  expect(JSON.parse(contents.get(storageKey)!)).toEqual([slot]);
});

it.each(['returns false', 'rejects'])('records a failed launch when the callback %s', async (mode) => {
  if (mode === 'rejects') trigger.mockRejectedValueOnce(new Error('Could not launch'));
  else trigger.mockResolvedValueOnce(false);
  await service.check();
  await service.check(scheduledAt + 20_000);

  expect(trigger).toHaveBeenCalledTimes(1);
  expectOutcome('scheduleFailed');
  expect(state.addLog).toHaveBeenCalledTimes(1);
});

it('skips a busy instance and records the outcome once', async () => {
  state.instances = [instance({ isRunning: true })];
  await service.check();
  await service.check(scheduledAt + 20_000);

  expect(trigger).not.toHaveBeenCalled();
  expectOutcome('scheduleBusy');
  expect(state.addLog).toHaveBeenCalledTimes(1);
});

it('records a missed slot without starting or reporting it twice', async () => {
  await service.check(scheduledAt - minute);
  await service.check(scheduledAt + minute);
  await service.check(scheduledAt + 2 * minute);

  expect(trigger).not.toHaveBeenCalled();
  expectOutcome('scheduleMissed');
  expect(state.addLog).toHaveBeenCalledTimes(1);
  expect(JSON.parse(contents.get(storageKey)!)).toEqual([slot]);
});

it('drops records older than 48 hours and retains newer ones', async () => {
  state.instances = [];
  const expired = 'instance:2026-12-07-09-59';
  const fresh = 'instance:2026-12-07-10-01';
  contents.set(storageKey, JSON.stringify([expired, fresh]));

  await service.check(scheduledAt);

  expect(JSON.parse(contents.get(storageKey)!)).toEqual([fresh]);
});

it('migrates legacy keys with multiple colons and preserves trigger deduplication', async () => {
  contents.set(storageKey, JSON.stringify([slot, 'instance:legacy:policy:2026-12-09-10-00']));
  await service.check();

  expect(trigger).not.toHaveBeenCalled();
  expect(JSON.parse(contents.get(storageKey)!)).toEqual([slot]);
});

it('does not overlap checks while the trigger callback is pending', async () => {
  let complete!: (started: boolean) => void;
  trigger.mockImplementationOnce(() => new Promise<boolean>((resolve) => { complete = resolve; }));
  const pending = service.check();
  await service.check(scheduledAt + minute);
  expect(trigger).toHaveBeenCalledTimes(1);
  expect(state.addLog).not.toHaveBeenCalled();

  complete(true);
  await pending;
  expectOutcome('scheduleStarted', 'success');
});

it('checks at :59 on the first visible event and ignores the paired focus event', async () => {
  vi.setSystemTime(scheduledAt - 15_000);
  const check = vi.spyOn(service, 'check');
  service.start();
  check.mockClear();
  vi.setSystemTime(scheduledAt + 59_000);
  documentEvents.dispatchEvent(new Event('visibilitychange'));
  windowEvents.dispatchEvent(new Event('focus'));

  expect(check).toHaveBeenCalledTimes(1);
  expect(trigger).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(2_001);
  expect(check).toHaveBeenCalledTimes(1);
  expectOutcome('scheduleStarted', 'success');
  expect(state.addLog).toHaveBeenCalledTimes(1);

  documentEvents.visibilityState = 'hidden';
  documentEvents.dispatchEvent(new Event('visibilitychange'));
  expect(check).toHaveBeenCalledTimes(1);
  windowEvents.dispatchEvent(new Event('focus'));
  expect(check).toHaveBeenCalledTimes(2);
});

it('clears the event cooldown on stop so focus can check immediately after restart', () => {
  vi.setSystemTime(scheduledAt - minute);
  const check = vi.spyOn(service, 'check');
  service.start();
  windowEvents.dispatchEvent(new Event('focus'));
  service.stop();
  expect(vi.getTimerCount()).toBe(0);

  service.start();
  check.mockClear();
  windowEvents.dispatchEvent(new Event('focus'));
  expect(check).toHaveBeenCalledTimes(1);
});

it.each(['{broken', '{"not":"an array"}'])('recovers from malformed storage %s', async (raw) => {
  contents.set(storageKey, raw);
  await service.check();

  expectOutcome('scheduleStarted', 'success');
  expect(JSON.parse(contents.get(storageKey)!)).toEqual([slot]);
});

it('discards non-string and invalid calendar slots without losing valid keys', async () => {
  contents.set(storageKey, JSON.stringify([
    123, null, 'invalid', 'future:2026-12-32-10-00', 'future:2026-13-01-10-00',
    'future:2026-12-09-24-00', 'future:2026-12-09-10-60', slot,
  ]));

  await service.check();

  expect(trigger).not.toHaveBeenCalled();
  expect(JSON.parse(contents.get(storageKey)!)).toEqual([slot]);
});

it('ignores invalid policies and timestamps while checking valid schedules', async () => {
  const malformedPolicies = [
    null,
    { ...policy(), weekdays: null },
    { ...policy(), times: '10:00' },
    { ...policy(), weekdays: [String(new Date(scheduledAt).getDay())] },
    { ...policy(), times: [1000] },
    policy(),
  ] as unknown as SchedulePolicy[];
  state.instances = [
    instance({ id: 'broken', schedulePolicies: 'invalid' as unknown as SchedulePolicy[] }),
    instance({ schedulePolicies: malformedPolicies }),
  ];

  await service.check(Number.NaN);
  expect(contents.has(storageKey)).toBe(false);
  await service.check(scheduledAt);

  expect(trigger).toHaveBeenCalledExactlyOnceWith(state.instances[1], 'Morning task', '10:00');
  expectOutcome('scheduleStarted', 'success');
});
