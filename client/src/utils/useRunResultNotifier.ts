import { useEffect } from 'react';

import i18n from '@/i18n';
import { maaService, type MaaCallbackDetails } from '@/services/maaService';
import { consumeScheduleTrigger } from '@/services/scheduleService';
import { clearManualStopRequested, consumeManualStopRequested } from '@/services/taskStopService';
import { useAppStore } from '@/stores/appStore';
import { buildFishingSummary } from '@/utils/fishingSummary';
import { loggers } from '@/utils/logger';
import { dispatchExternalNotification } from '@/utils/sendExternalNotification';
import { buildTaskFailureHint } from '@/utils/taskFailureHints';
import { isTauri } from '@/utils/paths';

const log = loggers.task;

interface FailedTask {
  name: string;
  entry?: string;
  error?: string;
}

interface RunResult {
  succeeded: string[];
  failed: FailedTask[];
}

interface TaskCallbackEvent {
  message: string;
  details: MaaCallbackDetails;
  at: number;
}

/** 回调先于 maaTaskIdMapping 同步到达时的缓存上限，避免长时间运行无界增长。 */
const MAX_PENDING_CALLBACKS = 200;

/** 待回放回调的有效期：超过后视为无法归属的残留（如常驻辅助任务）。 */
const PENDING_TTL_MS = 10 * 60 * 1000;

/** 停止后等待回调回放的上限：后端状态回填有 300ms 防抖，1.5s 足够。 */
const PENDING_REPLAY_GRACE_MS = 1_500;

/**
 * 结算约定：一轮运行只结算一次，闸门是「本轮是否由用户主动停止」（后端标记 + 失败条件）。
 *
 * 未来若引入自动重试，回调上下文需携带 run_id / selected_task_id / attempt：
 * 以 run_id 判定是否已结算，attempt 只用于展示，等待重试期间不得结算、不得发送。
 * 当前实现用实例级停止标记与回调时间戳做最小近似，重试功能落地时请据此扩展，
 * 不要在其之上再叠加新的时间窗口逻辑。
 */

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

/** 同一天只写 HH:MM，跨天时带上日期，避免定时每日报告的时间含糊。 */
function formatTimeOfDay(ms: number, referenceMs: number): string {
  const date = new Date(ms);
  const reference = new Date(referenceMs);
  const time = `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  const sameDay =
    date.getFullYear() === reference.getFullYear() &&
    date.getMonth() === reference.getMonth() &&
    date.getDate() === reference.getDate();
  return sameDay ? time : `${date.getMonth() + 1}/${date.getDate()} ${time}`;
}

function formatDuration(startMs: number, endMs: number): string {
  const totalMinutes = Math.max(0, Math.round((endMs - startMs) / 60_000));
  if (totalMinutes >= 60) {
    return i18n.t('taskRuntime.notifyDurationHoursMinutes', {
      hours: Math.floor(totalMinutes / 60),
      minutes: totalMinutes % 60,
    });
  }
  if (totalMinutes >= 1) {
    return i18n.t('taskRuntime.notifyDurationMinutes', { minutes: totalMinutes });
  }
  return i18n.t('taskRuntime.notifyDurationUnderMinute');
}

/**
 * 一轮运行结束后按外部通知设置推送一条汇总报告。
 *
 * 场景定位：定时启动的每日任务与长时间挂机钓鱼都无人值守，报告即用户在手机上
 * 了解执行情况的唯一渠道，因此正文包含触发来源（定时策略）、运行时段与耗时、
 * 成功任务清单、逐条失败原因（优先复用界面失败提示，其次回调 error），
 * 本轮有钓鱼活动时再附渔获统计小结（见 fishingSummary）。
 *
 * 状态映射（与方案 §5.3 对应）：
 * - 任务结果只来自 Tasker.Task.Succeeded / Failed 回调；被取消、跳过或未知状态的任务
 *   不产生这两种回调，不计入成功 / 失败数。
 * - 回调到达时 maaTaskIdMapping 可能尚未同步（后端状态有 300ms 防抖），此时先按
 *   task_id 缓存，映射就绪后**批量**回放（同一批可能含成功与失败），回放完成后再结算，
 *   避免逐条回放时提前用不完整的结果发送。
 * - 实例停止后若仍有未归属回调，结算挂起最多 1.5s；回放到的结果会并入本轮。
 * - 手动停止以后端记录为准：`stop_task_impl` 统一打标（桌面端与 Web UI 的停止都会经过），
 *   结算时 consume，命中即不发；前端的 isRunning / instanceTaskStatus 只作兜底。
 * - 结算过的实例记入 finishedSettlements，之后的迟到回调直接丢弃，不再污染下一轮。
 * - 每轮运行有独立的代次（runGeneration）：新一轮启动会作废上一轮未结算的缓存与计时器，
 *   结算过程中若代次变化则放弃旧轮，绝不删除新一轮已积累的结果。
 * - 没有任何任务结果时不发送；混合结果（部分成功、部分失败）按「有失败」处理。
 * - 发送失败只记日志，不影响任务执行结果与状态结算。
 */
export function useRunResultNotifier(): void {
  useEffect(() => {
    if (!isTauri()) return;
    const results = new Map<string, RunResult>();
    const runStartedAt = new Map<string, number>();
    // 已结算签名（实例 id + 本轮开始时刻 + 结果清单）→ 结算时间，防同一轮重复发送。
    // 必须包含开始时刻：同一实例每天跑相同任务、结果相同是常态，只用任务清单做签名
    // 会把后续运行误判为重复而漏发（开始时刻即本轮的运行标识）。
    const settled = new Map<string, number>();
    // task_id → 尚未能归属到实例的回调，等待 maaTaskIdMapping 同步后回放。
    const pendingCallbacks = new Map<number, TaskCallbackEvent>();
    // 已停止但回调还没到齐的实例：暂不结算，等回放或超时兜底。
    const stoppedAwaitingSettle = new Set<string>();
    // 已结算过的实例：迟到回调据此丢弃，避免"已停止就丢"误伤尚未结算的轮次。
    const finishedSettlements = new Set<string>();
    const settleTimers = new Map<string, ReturnType<typeof setTimeout>>();
    // 每个实例的运行代次：新一轮启动时 +1，用于判定一次结算是否还属于同一轮。
    const runGeneration = new Map<string, number>();
    let cancelled = false;
    let unlisten: (() => void) | undefined;

    const resolveCallbackTarget = (taskId: number) => {
      const state = useAppStore.getState();
      for (const [instanceId, mapping] of Object.entries(state.maaTaskIdMapping)) {
        const selectedId = mapping[taskId];
        if (!selectedId) continue;
        const task = state.instances
          .find((item) => item.id === instanceId)
          ?.selectedTasks.find((item) => item.id === selectedId);
        if (!task) continue;
        return { instanceId, task };
      }
      return null;
    };

    /** 把一条任务回调记到所属实例的结果缓存里；归属不到时返回 false。 */
    const recordCallback = (message: string, details: MaaCallbackDetails): boolean => {
      const taskId = details.task_id;
      if (taskId === undefined) return true;
      const target = resolveCallbackTarget(taskId);
      if (!target) return false;
      const { instanceId, task } = target;
      if (cancelled) return true;
      if (!runStartedAt.has(instanceId)) runStartedAt.set(instanceId, Date.now());
      const state = useAppStore.getState();
      const label = state.taskIdToName[taskId] ?? task.customName ?? task.taskName;
      const result = results.get(instanceId) ?? { succeeded: [], failed: [] };
      if (message === 'Tasker.Task.Succeeded') {
        result.succeeded.push(label);
      } else {
        const error = details.error?.trim();
        result.failed.push({
          name: label,
          entry: details.entry,
          error: error ? error.slice(0, 200) : undefined,
        });
      }
      results.set(instanceId, result);
      return true;
    };

    const cachePending = (taskId: number, event: TaskCallbackEvent) => {
      const now = Date.now();
      // 过期清理：常驻辅助等任务的回调可能永远对不上实例，不能无限占用缓存。
      for (const [id, item] of pendingCallbacks) {
        if (now - item.at > PENDING_TTL_MS) pendingCallbacks.delete(id);
      }
      if (pendingCallbacks.size >= MAX_PENDING_CALLBACKS) {
        let oldestId: number | undefined;
        let oldestAt = Number.POSITIVE_INFINITY;
        for (const [id, item] of pendingCallbacks) {
          if (item.at < oldestAt) {
            oldestAt = item.at;
            oldestId = id;
          }
        }
        if (oldestId !== undefined) {
          pendingCallbacks.delete(oldestId);
          log.warn(
            `[notifier] 待回放回调缓存已满（${MAX_PENDING_CALLBACKS}），淘汰最旧任务 task_id=${oldestId}`,
          );
        }
      }
      pendingCallbacks.set(taskId, { ...event, at: now });
    };

    const applyCallback = (message: string, details: MaaCallbackDetails) => {
      if (message !== 'Tasker.Task.Succeeded' && message !== 'Tasker.Task.Failed') return;
      if (details.task_id === undefined || details.entry === 'MaaTaskerPostStop') return;
      if (recordCallback(message, details)) return;
      cachePending(details.task_id, { message, details, at: Date.now() });
    };

    const clearSettleTimer = (instanceId: string) => {
      const timer = settleTimers.get(instanceId);
      if (timer !== undefined) {
        clearTimeout(timer);
        settleTimers.delete(instanceId);
      }
    };

    /** 结算一次运行；定时来源、手动停止与后端取消标记都在这里消费，不留给下一轮。 */
    const trySettle = async (instanceId: string) => {
      clearSettleTimer(instanceId);
      stoppedAwaitingSettle.delete(instanceId);
      if (cancelled) return;
      const state = useAppStore.getState();
      if (state.instances.find((item) => item.id === instanceId)?.isRunning) return;
      const generation = runGeneration.get(instanceId) ?? 0;
      // 后端标记覆盖 Web UI 发起的停止：浏览器侧的停止不会经过桌面端前端的内存标记。
      const backendStop = await maaService.takeStopRequest(instanceId);
      if (cancelled) return;

      const latest = useAppStore.getState();
      // 等待后端标记期间可能已经启动了新一轮，此时代次已变，旧轮直接放弃。
      // 必须在删除缓存之前判断：否则会把新一轮刚开始积累的结果一并清掉（漏报）。
      if ((runGeneration.get(instanceId) ?? 0) !== generation) {
        log.info(`[notifier] 实例 ${instanceId} 在结算等待期间启动新一轮，放弃旧轮结算`);
        return;
      }
      if (latest.instances.find((item) => item.id === instanceId)?.isRunning) return;

      const scheduleMark = consumeScheduleTrigger(instanceId);
      const manualStop = consumeManualStopRequested(instanceId);
      const result = results.get(instanceId);
      results.delete(instanceId);
      const startedAt = runStartedAt.get(instanceId);
      runStartedAt.delete(instanceId);
      finishedSettlements.add(instanceId);

      const { externalNotification, instanceTaskStatus } = latest;
      const { delivery, configs } = externalNotification;
      if (manualStop || backendStop || instanceTaskStatus[instanceId] === null) return;
      if (!delivery.enable || configs.length === 0 || !result) return;
      const hasFailed = result.failed.length > 0;
      if (hasFailed ? !delivery.sendWhenError : !delivery.sendWhenComplete) return;
      const signature = `${instanceId}|${startedAt ?? 'unknown'}|${result.succeeded.join('\u0000')}|${result.failed.map((f) => f.name).join('\u0000')}`;
      if (settled.has(signature)) return;
      settled.set(signature, Date.now());
      // 清理 24 小时前的旧签名，避免长时间运行无界增长
      for (const [key, at] of settled) {
        if (Date.now() - at > 24 * 60 * 60 * 1000) settled.delete(key);
      }

      const instanceName =
        latest.instances.find((item) => item.id === instanceId)?.name ?? instanceId;
      const endedAt = Date.now();
      const separator = i18n.t('residentAssist.itemSeparator');
      const lines = [i18n.t('taskRuntime.notifyConfig', { name: instanceName })];
      if (scheduleMark) {
        lines.push(
          i18n.t('taskRuntime.notifySourceSchedule', {
            policy: scheduleMark.policyName,
            time: scheduleMark.slotLabel,
          }),
        );
      }
      if (startedAt) {
        lines.push(
          i18n.t('taskRuntime.notifyTimeRange', {
            start: formatTimeOfDay(startedAt, endedAt),
            end: formatTimeOfDay(endedAt, endedAt),
            duration: formatDuration(startedAt, endedAt),
          }),
        );
      }
      if (result.succeeded.length > 0) {
        lines.push(
          i18n.t('taskRuntime.notifySucceededList', {
            count: result.succeeded.length,
            tasks: result.succeeded.join(separator),
          }),
        );
      } else {
        lines.push(i18n.t('taskRuntime.notifySucceeded', { count: 0 }));
      }
      for (const failed of result.failed) {
        const hint =
          buildTaskFailureHint({ entryName: failed.entry ?? '', taskLabel: failed.name }) ??
          failed.error;
        lines.push(
          i18n.t('taskRuntime.notifyFailedItem', {
            task: hint ? `${failed.name}（${hint}）` : failed.name,
          }),
        );
      }
      // 挂机钓鱼场景：本轮有钓鱼场次时附渔获小结（读取失败自动跳过）
      if (startedAt) {
        const fishingSummary = await buildFishingSummary(startedAt, endedAt);
        if (fishingSummary) lines.push('', fishingSummary);
      }
      const title = hasFailed
        ? i18n.t('taskRuntime.notifyFailedTitle', { count: result.failed.length })
        : i18n.t('taskRuntime.notifySuccessTitle');
      await dispatchExternalNotification(configs, title, lines.join('\n'));
    };

    /** 停止事件入口：还有回调没归属时先挂起，等回放或超时后再结算。 */
    const maybeSettle = (instanceId: string) => {
      if (cancelled) return;
      stoppedAwaitingSettle.add(instanceId);
      // 只要还有任何一条回调没能归属，就先等一个宽限期：短任务可能只到了部分结果，
      // 立即结算会把「成功 + 未到齐的失败」误报成全部成功。
      if (pendingCallbacks.size > 0) {
        if (!settleTimers.has(instanceId)) {
          settleTimers.set(
            instanceId,
            setTimeout(() => {
              void trySettle(instanceId);
            }, PENDING_REPLAY_GRACE_MS),
          );
        }
        return;
      }
      void trySettle(instanceId);
    };

    /** 映射更新后批量回放缓存；回放完再统一结算，避免逐条结算用不完整结果发报告。 */
    const replayPending = () => {
      if (pendingCallbacks.size === 0) return;
      const touched = new Set<string>();
      for (const [taskId, event] of Array.from(pendingCallbacks.entries())) {
        const target = resolveCallbackTarget(taskId);
        if (!target) continue;
        const instanceId = target.instanceId;
        const running = useAppStore
          .getState()
          .instances.find((item) => item.id === instanceId)?.isRunning;
        // 只有"已停止且已结算过"的实例才丢弃迟到回调；
        // 已停止但还在等待结算（或还没进入结算）的必须收下，否则短任务会漏报。
        if (!running && !stoppedAwaitingSettle.has(instanceId) && finishedSettlements.has(instanceId)) {
          pendingCallbacks.delete(taskId);
          continue;
        }
        pendingCallbacks.delete(taskId);
        recordCallback(event.message, event.details);
        touched.add(instanceId);
      }
      for (const instanceId of touched) {
        if (stoppedAwaitingSettle.has(instanceId)) maybeSettle(instanceId);
      }
    };

    void maaService
      .onCallback((message, details) => {
        applyCallback(message, details);
      })
      .then((stop) => {
        if (cancelled) stop();
        else unlisten = stop;
      });

    const unsubscribeMapping = useAppStore.subscribe(
      (state) => state.maaTaskIdMapping,
      () => replayPending(),
    );

    const unsubscribe = useAppStore.subscribe(
      (state) => state.instances,
      (instances, previous) => {
        // 记录运行开始时刻（开始时间以状态翻转为准，回调到达时兜底补记）；
        // 新一轮开始时清掉上一轮可能残留的手动停止标记与结算记录。
        for (const instance of instances) {
          if (!instance.isRunning) continue;
          if (previous.find((item) => item.id === instance.id)?.isRunning) continue;
          const instanceId = instance.id;
          clearManualStopRequested(instanceId);
          finishedSettlements.delete(instanceId);
          // 新一轮开始：上一轮若还挂在等待结算（宽限计时器 + 残留结果）必须整体作废。
          // 否则旧计时器发现实例"正在运行"会直接返回，残留结果会并入新一轮的汇总。
          if (results.has(instanceId) || settleTimers.has(instanceId)) {
            log.info(`[notifier] 实例 ${instanceId} 在上一轮未结算时重新启动，丢弃上一轮残留`);
          }
          clearSettleTimer(instanceId);
          stoppedAwaitingSettle.delete(instanceId);
          results.delete(instanceId);
          runStartedAt.delete(instanceId);
          // 待回放里属于本实例的回调来自上一轮，回放到新一轮会串轮，直接丢弃。
          const mapping = useAppStore.getState().maaTaskIdMapping[instanceId];
          if (mapping) {
            for (const taskId of Object.keys(mapping)) {
              pendingCallbacks.delete(Number(taskId));
            }
          }
          runGeneration.set(instanceId, (runGeneration.get(instanceId) ?? 0) + 1);
          runStartedAt.set(instanceId, Date.now());
        }

        for (const instance of previous) {
          if (!instance.isRunning) continue;
          if (instances.find((item) => item.id === instance.id)?.isRunning) continue;
          const instanceId = instance.id;
          // 结算必须等同一任务内的同步更新全部落地后再读状态：停止链路
          // （taskStopService.cleanupTaskState、Toolbar 启动失败分支）会先置
          // isRunning=false、再置 instanceTaskStatus，两次 set 同步连续发生。
          queueMicrotask(() => {
            if (cancelled) return;
            if (
              useAppStore.getState().instances.find((item) => item.id === instanceId)?.isRunning
            )
              return;
            maybeSettle(instanceId);
          });
        }
      },
    );

    return () => {
      cancelled = true;
      unlisten?.();
      unsubscribeMapping();
      unsubscribe();
      for (const timer of settleTimers.values()) clearTimeout(timer);
      settleTimers.clear();
    };
  }, []);
}
