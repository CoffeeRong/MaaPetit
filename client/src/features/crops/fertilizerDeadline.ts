import { parseClockMinutes, type FertilizerDeadlineStatus } from '@/catalog/fertilizer';

const MIN_DEADLINE_TIER_MINUTES = 160;
export const MAX_DEADLINE_TIER_MINUTES = 1200;
export const isDeadlineTier = (tier: { bags: number; minutes: number }) =>
  tier.bags >= 10 && tier.minutes >= MIN_DEADLINE_TIER_MINUTES && tier.minutes <= MAX_DEADLINE_TIER_MINUTES;

export function deadlineAt(now: Date, clock: string, day?: 'today' | 'tomorrow') {
  const minutes = parseClockMinutes(clock)!;
  const result = new Date(now);
  result.setHours(0, minutes, 0, 0);
  if (day === 'tomorrow' || (day === undefined && result <= now)) {
    result.setDate(result.getDate() + 1);
  }
  return result;
}

export function formatDeadlineFinish(status: FertilizerDeadlineStatus, t: (key: string, opts: { time: string }) => string) {
  return t(status.finishDay === 'today' ? 'cropWorkbench.deadlineBadgeToday' : 'cropWorkbench.deadlineBadgeTomorrow', {
    time: status.finishClock,
  });
}
