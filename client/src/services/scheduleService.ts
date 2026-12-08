import i18n from '@/i18n';
import { useAppStore } from '@/stores/appStore';
import { loggers } from '@/utils';
import type { Instance } from '@/types/interface';

const log = loggers.task;

const STORAGE_KEY_TRIGGERED = 'mxu_schedule_triggeredSlots';

const CHECK_INTERVAL_MS = 30_000; // 每 30 秒轮询一次（分钟精度下降低到点延迟）
const SLOT_TTL_MS = 48 * 60 * 60 * 1000; // 触发记录保留 48 小时
const MINUTE_MS = 60_000;
const DEBOUNCE_MS = 2_000; // 事件触发后 2 秒内去重

export type ScheduleTriggerCallback = (
  instance: Instance,
  policyName: string,
  slotLabel: string,
) => Promise<boolean>;

export interface ScheduleTriggerMark {
  policyName: string;
  slotLabel: string;
  at: number;
}

/**
 * 最近一次定时触发记录（按实例）：运行结果通知在结算时消费，
 * 用于在报告中标注「由定时策略触发」；启动失败时则由触发方直接发通知，
 * 不留标记。标记只在内存中，超过 24 小时视为过期。
 */
const lastScheduleTriggers = new Map<string, ScheduleTriggerMark>();

export function recordScheduleTrigger(
  instanceId: string,
  policyName: string,
  slotLabel: string,
): void {
  lastScheduleTriggers.set(instanceId, { policyName, slotLabel, at: Date.now() });
}

export function consumeScheduleTrigger(instanceId: string): ScheduleTriggerMark | null {
  const mark = lastScheduleTriggers.get(instanceId);
  if (!mark) return null;
  lastScheduleTriggers.delete(instanceId);
  return Date.now() - mark.at < 24 * 60 * 60 * 1000 ? mark : null;
}

/** 启动失败或取消时清除标记，避免被下一次运行错误继承。 */
export function clearScheduleTrigger(instanceId: string): void {
  lastScheduleTriggers.delete(instanceId);
}

function formatSlotKey(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  const h = String(date.getHours()).padStart(2, '0');
  const mi = String(date.getMinutes()).padStart(2, '0');
  return `${y}-${m}-${d}-${h}-${mi}`;
}

function formatSlotTime(date: Date): string {
  const hours = String(date.getHours()).padStart(2, '0');
  const minutes = String(date.getMinutes()).padStart(2, '0');
  return hours + ':' + minutes;
}

function matchingPolicy(instance: Instance, date: Date, time: string) {
  return instance.schedulePolicies?.find(
    (policy) => policy.enabled && policy.weekdays.includes(date.getDay()) && policy.times?.includes(time),
  );
}

type ScheduleOutcome = 'scheduleMissed' | 'scheduleBusy' | 'scheduleStarted' | 'scheduleFailed';

function buildTriggeredSlotKey(instanceId: string, slotStr: string): string {
  return `${instanceId}:${slotStr}`;
}

function normalizeTriggeredSlotKey(key: string): string | null {
  const lastColon = key.lastIndexOf(':');
  if (lastColon <= 0) {
    return null;
  }

  const slotStr = key.substring(lastColon + 1);
  if (!/^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}$/.test(slotStr)) {
    return null;
  }

  const prefix = key.substring(0, lastColon);
  const firstColon = prefix.indexOf(':');
  const instanceId = firstColon === -1 ? prefix : prefix.substring(0, firstColon);

  return instanceId ? buildTriggeredSlotKey(instanceId, slotStr) : null;
}

class ScheduleService {
  private intervalId: ReturnType<typeof setInterval> | null = null;
  private checking = false;
  private lastCheckedMinute: number | null = null;
  private sessionSlots = new Set<string>();
  private storedSnapshot: string | null = null;
  private triggerFn: ScheduleTriggerCallback | null = null;
  private debounceTimer: ReturnType<typeof setTimeout> | null = null;

  private getTriggeredSlots(now: number): Set<string> {
    const slots = new Set(this.sessionSlots);
    try {
      const stored: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY_TRIGGERED) ?? '[]');
      if (Array.isArray(stored)) {
        for (const item of stored) {
          if (typeof item !== 'string') continue;
          const key = normalizeTriggeredSlotKey(item);
          if (key) slots.add(key);
        }
      }
    } catch (error) {
      log.warn('[调度器] 无法读取触发记录:', error);
    }

    const cutoff = now - SLOT_TTL_MS;
    for (const key of slots) {
      const [y, mo, d, h, mi] = key.slice(key.lastIndexOf(':') + 1).split('-').map(Number);
      if (new Date(y, mo - 1, d, h, mi).getTime() < cutoff) slots.delete(key);
    }
    return slots;
  }

  private setTriggeredSlots(slots: Set<string>) {
    this.sessionSlots = slots;
    const snapshot = JSON.stringify([...slots]);
    if (snapshot === this.storedSnapshot) return;
    try {
      localStorage.setItem(STORAGE_KEY_TRIGGERED, snapshot);
      this.storedSnapshot = snapshot;
    } catch (error) {
      log.warn('[调度器] 无法保存触发记录:', error);
    }
  }

  private report(instance: Instance, policy: string, time: string, outcome: ScheduleOutcome) {
    const message = i18n.t('logs.messages.' + outcome, { policy, time });
    const type = outcome === 'scheduleStarted' ? 'success' : 'warning';
    log.info('[调度器]', instance.name, message);
    useAppStore.getState().addLog(instance.id, { type, message });
  }

  setTriggerCallback(fn: ScheduleTriggerCallback | null) {
    this.triggerFn = fn;
  }

  start() {
    if (this.intervalId) return;

    log.info('[调度器] 启动，轮询间隔', CHECK_INTERVAL_MS / 1000, '秒');

    this.check();
    this.intervalId = setInterval(() => this.check(), CHECK_INTERVAL_MS);

    document.addEventListener('visibilitychange', this.handleVisibilityChange);
    window.addEventListener('focus', this.handleFocus);
  }

  stop() {
    if (this.intervalId) {
      clearInterval(this.intervalId);
      this.intervalId = null;
    }
    if (this.debounceTimer) {
      clearTimeout(this.debounceTimer);
      this.debounceTimer = null;
    }

    document.removeEventListener('visibilitychange', this.handleVisibilityChange);
    window.removeEventListener('focus', this.handleFocus);

    this.lastCheckedMinute = null;
    log.info('[调度器] 已停止');
  }

  private handleVisibilityChange = () => {
    if (document.visibilityState === 'visible') {
      log.info('[调度器] 窗口可见，触发检查');
      this.debouncedCheck();
    }
  };

  private handleFocus = () => {
    log.info('[调度器] 窗口获得焦点，触发检查');
    this.debouncedCheck();
  };

  private debouncedCheck() {
    if (this.debounceTimer) {
      clearTimeout(this.debounceTimer);
    }
    this.debounceTimer = setTimeout(() => {
      this.debounceTimer = null;
      this.check();
    }, DEBOUNCE_MS);
  }

  async check(now = Date.now()) {
    if (this.checking || !this.triggerFn) return;
    this.checking = true;
    const trigger = this.triggerFn;

    try {
      const currentMinute = Math.floor(now / MINUTE_MS) * MINUTE_MS;
      const previousMinute = this.lastCheckedMinute ?? currentMinute;
      this.lastCheckedMinute = currentMinute;
      const slots = this.getTriggeredSlots(now);
      const { instances } = useAppStore.getState();

      // 只记录应用运行期间错过的时间槽，唤醒后不补跑旧任务。
      const firstMissed = Math.max(previousMinute + MINUTE_MS, currentMinute - SLOT_TTL_MS);
      for (let minute = firstMissed; minute < currentMinute; minute += MINUTE_MS) {
        const date = new Date(minute);
        const time = formatSlotTime(date);
        const slot = formatSlotKey(date);
        for (const instance of instances) {
          const policy = matchingPolicy(instance, date, time);
          if (!policy) continue;
          const key = buildTriggeredSlotKey(instance.id, slot);
          if (slots.has(key)) continue;
          slots.add(key);
          this.report(instance, policy.name, slot.slice(0, 10) + ' ' + time, 'scheduleMissed');
        }
      }

      const date = new Date(currentMinute);
      const time = formatSlotTime(date);
      const slot = formatSlotKey(date);
      this.setTriggeredSlots(slots);
      for (const instance of instances) {
        const policy = matchingPolicy(instance, date, time);
        if (!policy) continue;
        const key = buildTriggeredSlotKey(instance.id, slot);
        if (slots.has(key)) continue;

        const fresh = useAppStore.getState().instances.find((item) => item.id === instance.id);
        if (!fresh) continue;
        slots.add(key);
        this.setTriggeredSlots(slots);

        if (fresh.isRunning) {
          this.report(fresh, policy.name, time, 'scheduleBusy');
          continue;
        }

        let started = false;
        try {
          started = await trigger(fresh, policy.name, time);
        } catch (error) {
          log.error('[调度器] 触发失败:', error);
        }
        this.report(fresh, policy.name, time, started ? 'scheduleStarted' : 'scheduleFailed');
      }
    } finally {
      this.checking = false;
    }
  }
}

export const scheduleService = new ScheduleService();
