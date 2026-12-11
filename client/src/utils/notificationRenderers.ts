import i18n from '@/i18n';
import { defaultExternalNotificationSettings, type ExternalNotificationDeliverySettings } from '@/types/config';
import { formatFishingSummary } from '@/utils/fishingSummary';
import type { NotificationReport } from '@/utils/notificationReport';

export interface PlainNotification {
  title: string;
  content: string;
}

function formatTime(ms: number, includeDate: boolean): string {
  return new Intl.DateTimeFormat(i18n.resolvedLanguage, {
    ...(includeDate && { year: 'numeric', month: '2-digit', day: '2-digit', timeZoneName: 'short' }),
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(ms);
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

export function renderPlain(
  report: NotificationReport,
  settings: Partial<ExternalNotificationDeliverySettings> = defaultExternalNotificationSettings.delivery,
): PlainNotification {
  const t = i18n.t.bind(i18n);
  const instance = settings.includeConfigName === false
    ? t('notificationReport.reportHidden')
    : report.instanceName || t('notificationReport.reportUnknown');
  const lines = [t('taskRuntime.notifyConfig', { name: instance })];
  if (report.source) {
    lines.push(t('notificationReport.reportScheduleSource', {
      policy: report.source.policyName || t('notificationReport.reportUnknown'),
      time: report.source.slotLabel || t('notificationReport.reportUnknown'),
    }));
  } else {
    lines.push(t('notificationReport.reportSourceUnknown'));
  }
  if (report.kind === 'schedule_start_failed') {
    lines.push(t('notificationReport.reportScheduleFailed'), t('notificationReport.reportScheduleAdvice'));
    return { title: t('taskRuntime.notifyScheduleStartFailedTitle'), content: lines.join('\n') };
  }

  if (report.time) {
    const { startedAt, endedAt } = report.time;
    const crossesDay = new Date(startedAt).toDateString() !== new Date(endedAt).toDateString();
    lines.push(t('notificationReport.reportApproximateTime', {
      start: formatTime(startedAt, crossesDay),
      end: formatTime(endedAt, crossesDay),
      duration: formatDuration(startedAt, endedAt),
    }));
  }

  const successes = report.tasks.filter((task) => task.seenSucceeded && !task.seenFailed);
  const failures = report.tasks.filter((task) => task.seenFailed);
  const conflicts = failures.filter((task) => task.seenSucceeded).length;
  const failed = failures.length - conflicts;
  const title = failed > 0
    ? conflicts > 0
      ? t('taskRuntime.notifyMixedTitle', { failed, conflicts })
      : t('taskRuntime.notifyFailedTitle', { count: failed })
    : conflicts > 0
      ? t('taskRuntime.notifyConflictTitle', { count: conflicts })
      : t('notificationReport.reportNoFailureTitle');

  lines.push(t('notificationReport.reportCounts', { success: successes.length, failed, conflicts }));
  const label = (name: string) => name || t('taskRuntime.notifyUnnamedTask');
  for (const task of failures.slice(0, 5)) {
    const taskLabel = label(task.label);
    if (task.seenSucceeded) {
      lines.push(t('taskRuntime.notifyConflictItem', { task: taskLabel }));
    } else {
      const reason = t(task.hintKey ?? 'taskRuntime.notifyFailureGenericReason');
      lines.push(t('notificationReport.reportFailedItem', { task: taskLabel, reason }));
    }
  }
  if (failures.length > 5) {
    lines.push(t('notificationReport.reportMoreFailures', { count: failures.length - 5 }));
  }
  if (failures.length > 0) lines.push(t('notificationReport.reportFailureAdvice'));
  lines.push(t('notificationReport.reportCompletenessUnknown'));

  if (settings.detailLevel !== 'compact') {
    if (successes.length) {
      lines.push(t('notificationReport.reportSuccessfulTasks', {
        tasks: successes.slice(0, 10).map((task) => label(task.label)).join(t('residentAssist.itemSeparator')),
      }));
      if (successes.length > 10) {
        lines.push(t('notificationReport.reportMoreSuccesses', { count: successes.length - 10 }));
      }
    }
    if (report.fishing && settings.includeFishingStats !== false) {
      lines.push('', formatFishingSummary(report.fishing));
    }
  }
  return { title, content: lines.join('\n') };
}
