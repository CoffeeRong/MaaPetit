import { useEffect } from 'react';
import i18n from '@/i18n';
import { maaService } from '@/services/maaService';
import { consumeScheduleTrigger } from '@/services/scheduleService';
import { useAppStore } from '@/stores/appStore';
import { buildFishingSummary } from '@/utils/fishingSummary';
import { dispatchExternalNotification } from '@/utils/sendExternalNotification';
import { buildTaskFailureHint } from '@/utils/taskFailureHints';
import { isTauri } from '@/utils/paths';

interface FailedTask {
  name: string;
  entry?: string;
  error?: string;
}

interface RunResult {
  succeeded: string[];
  failed: FailedTask[];
}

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
 * - 实例由运行转停止时结算一次：聚合结果先从缓存移除，再加一次性结算标记，
 *   重复的停止事件、订阅重建都不会对同一轮结果重复发送。
 * - 手动停止（instanceTaskStatus 为 null）不发送（与旧版运行结果推送行为一致）；
 *   没有任何任务结果时不发送。
 * - 混合结果（部分成功、部分失败）按「有失败」处理：看 sendWhenError；
 *   全部成功看 sendWhenComplete。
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
    let cancelled = false;
    let unlisten: (() => void) | undefined;

    void maaService.onCallback((message, details) => {
      if (message !== 'Tasker.Task.Succeeded' && message !== 'Tasker.Task.Failed') return;
      if (details.task_id === undefined || details.entry === 'MaaTaskerPostStop') return;
      const state = useAppStore.getState();
      for (const [instanceId, mapping] of Object.entries(state.maaTaskIdMapping)) {
        const selectedId = mapping[details.task_id];
        if (!selectedId) continue;
        const task = state.instances.find((item) => item.id === instanceId)?.selectedTasks.find((item) => item.id === selectedId);
        if (!task) continue;
        if (!runStartedAt.has(instanceId)) runStartedAt.set(instanceId, Date.now());
        const label = state.taskIdToName[details.task_id] ?? task.customName ?? task.taskName;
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
      }
    }).then((stop) => {
      if (cancelled) stop();
      else unlisten = stop;
    });

    const unsubscribe = useAppStore.subscribe((state) => state.instances, (instances, previous) => {
      // 记录运行开始时刻（开始时间以状态翻转为准，回调到达时兜底补记）
      for (const instance of instances) {
        if (!instance.isRunning) continue;
        if (previous.find((item) => item.id === instance.id)?.isRunning) continue;
        if (!runStartedAt.has(instance.id)) runStartedAt.set(instance.id, Date.now());
      }

      for (const instance of previous) {
        if (!instance.isRunning || instances.find((item) => item.id === instance.id)?.isRunning) continue;
        const instanceId = instance.id;
        // 停止链路（taskStopService.cleanupTaskState、Toolbar 启动失败分支）先置
        // isRunning=false、随后才置 instanceTaskStatus=null，两次 set 同步发生在同一
        // 任务内。结算必须等这些同步更新全部落地后再读状态，否则读到停止前的
        // 'Running'，会把手动停止误判为自然结束而多发一条通知。
        queueMicrotask(() => {
          if (cancelled) return;
          if (useAppStore.getState().instances.find((item) => item.id === instanceId)?.isRunning) return;
          // 定时标记先于一切发送判断消费：无论本轮最终是否发送（通知关闭、手动停止、
          // 无结果），标记都不能留到下一轮被手动运行错误继承。
          const scheduleMark = consumeScheduleTrigger(instanceId);
          const result = results.get(instanceId);
          results.delete(instanceId);
          const startedAt = runStartedAt.get(instanceId);
          runStartedAt.delete(instanceId);
          const { externalNotification, instanceTaskStatus } = useAppStore.getState();
          const { delivery, configs } = externalNotification;
          if (!delivery.enable || configs.length === 0 || !result || instanceTaskStatus[instanceId] === null)
            return;
          const hasFailed = result.failed.length > 0;
          if (hasFailed ? !delivery.sendWhenError : !delivery.sendWhenComplete) return;
          const signature = `${instanceId}|${startedAt ?? 'unknown'}|${result.succeeded.join('\u0000')}|${result.failed.map((f) => f.name).join('\u0000')}`;
          if (settled.has(signature)) return;
          settled.set(signature, Date.now());
          // 清理 24 小时前的旧签名，避免长时间运行无界增长
          for (const [key, at] of settled) {
            if (Date.now() - at > 24 * 60 * 60 * 1000) settled.delete(key);
          }

          const endedAt = Date.now();
          void (async () => {
            const separator = i18n.t('residentAssist.itemSeparator');
            const lines = [i18n.t('taskRuntime.notifyConfig', { name: instance.name })];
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
          })();
        });
      }
    });

    return () => {
      cancelled = true;
      unlisten?.();
      unsubscribe();
    };
  }, []);
}
