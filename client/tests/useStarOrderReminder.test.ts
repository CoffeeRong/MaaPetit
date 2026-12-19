import { beforeEach, expect, it, vi } from 'vitest';

const host = vi.hoisted(() => ({
  listen: vi.fn().mockResolvedValue(() => {}),
  invoke: vi.fn().mockResolvedValue(undefined),
  submit: vi.fn().mockResolvedValue({ outcome: 'accepted' }),
  cancel: vi.fn().mockResolvedValue(undefined),
  begin: vi.fn(),
  master: { enabled: true },
  app: {
    explorationSettings: { AssistStarOrder: true, starOrderMuted: true, AssistDialogue: false },
    backendOS: 'windows',
    debugOverlay: { enabled: true, showMode: 'whenRunning', opacity: 100 },
    instances: [] as { isRunning: boolean }[],
    externalNotification: { delivery: { enable: true } },
  },
}));
vi.mock('react', () => ({ useEffect: (run: () => void) => run(), useRef: (current: unknown) => ({ current }) }));
vi.mock('zustand/react/shallow', () => ({ useShallow: (select: unknown) => select }));
vi.mock('@/utils/paths', () => ({ isTauri: () => true, isWindowsOS: () => true }));
vi.mock('@tauri-apps/api/event', () => ({ listen: host.listen }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: host.invoke }));
vi.mock('@/types/exploration', async (original) => ({
  ...await original<typeof import('@/types/exploration')>(),
  canRemindStarOrder: true,
}));
vi.mock('@/services/explorationService', () => ({
  useExplorationStore: Object.assign((select: (s: typeof host.master) => unknown) => select(host.master), { getState: () => host.master }),
}));
vi.mock('@/stores/appStore', () => ({
  useAppStore: Object.assign((select: (s: typeof host.app) => unknown) => select(host.app), { getState: () => host.app }),
}));
vi.mock('@/i18n', () => ({ default: { t: (key: string) => key } }));

vi.mock('@/components/app/subscriptionNotifications/subscriptionNotification', () => ({
  beginSubscriptionNotification: host.begin,
}));
vi.mock('@/utils/logger', () => ({ loggers: {} }));

import { DebugOverlaySyncBridge } from '@/components/DebugOverlaySyncBridge';
import { useStarOrderReminder } from '@/utils/useStarOrderReminder';

beforeEach(() => { vi.clearAllMocks(); });

function subscribe() {
  useStarOrderReminder();
  return host.listen.mock.calls.find(([event]) => event === 'star-order-hour')![1];
}

it('does not request recipients when automatic delivery is disabled or send without a plan', async () => {
  const receive = subscribe();
  const now = vi.spyOn(Date, 'now').mockReturnValue(3_600_000);
  try {
    host.app.externalNotification.delivery.enable = false;
    await receive({ payload: 1 });
    expect(host.begin).not.toHaveBeenCalled();
    host.app.externalNotification.delivery.enable = true;
    host.begin.mockResolvedValueOnce(null);
    await receive({ payload: 1 });
    expect(host.begin).toHaveBeenCalledExactlyOnceWith('starOrder');
    expect(host.submit).not.toHaveBeenCalled();
  } finally {
    host.app.externalNotification.delivery.enable = true;
    now.mockRestore();
  }
});

it.each([-5_000, -1, 0, 59_999])('allows clock skew but rejects stale events (offset %i ms)', async (offsetMs) => {
  host.begin.mockResolvedValue({ submit: host.submit, cancel: host.cancel });
  const receive = subscribe();
  const now = vi.spyOn(Date, 'now');
  const hourStart = Date.UTC(2026, 0, 1, 12);
  const event = { payload: hourStart / 3_600_000 };
  try {
    for (const offset of [-5_001, 60_000, 600_000, 3_600_000]) {
      now.mockReturnValue(hourStart + offset);
      await receive(event);
    }
    expect(host.begin).not.toHaveBeenCalled();
    now.mockReturnValue(hourStart + offsetMs);
    await receive(event);
    expect(host.begin).toHaveBeenCalledWith('starOrder');
    expect(host.submit).toHaveBeenCalledExactlyOnceWith(
      'residentAssist.features.AssistStarOrder.title', 'residentAssist.features.AssistStarOrder.message',
    );
    expect(host.cancel).toHaveBeenCalledTimes(1);
  } finally {
    now.mockRestore();
  }
});

it('rechecks F9 and expiry after the host captures recipients, releasing unused plans', async () => {
  const receive = subscribe();
  const now = vi.spyOn(Date, 'now').mockReturnValue(3_600_000);
  const submit = vi.fn();
  const cancel = vi.fn();
  try {
    for (const change of [() => { host.master.enabled = false; }, () => now.mockReturnValue(3_660_000)]) {
      host.master.enabled = true;
      host.begin.mockImplementationOnce(async () => { change(); return { submit, cancel }; });
      await receive({ payload: 1 });
    }
    expect(submit).not.toHaveBeenCalled();
    expect(cancel).toHaveBeenCalledTimes(2);
  } finally {
    host.master.enabled = true;
    now.mockRestore();
  }
});

it('keeps the task-only debug overlay hidden for the clock alone, without hiding real tasks', () => {
  const sync = () => {
    DebugOverlaySyncBridge({ ready: true });
    return host.invoke.mock.calls.at(-1)?.[1].options;
  };
  try {
    expect(sync()).toMatchObject({ taskRunning: false, visible: false });
    host.app.explorationSettings.AssistDialogue = true;
    expect(sync()).toMatchObject({ taskRunning: true, visible: true });
    host.app.explorationSettings.AssistDialogue = false;
    host.app.instances = [{ isRunning: true }];
    expect(sync()).toMatchObject({ taskRunning: true, visible: true });
    host.app.instances = [];
    host.app.debugOverlay.showMode = 'always';
    expect(sync()).toMatchObject({ taskRunning: false, visible: true });
  } finally {
    host.app.explorationSettings.AssistDialogue = false;
    host.app.instances = [];
    host.app.debugOverlay.showMode = 'whenRunning';
  }
});
