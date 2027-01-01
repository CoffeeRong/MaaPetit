import { useMemo } from 'react';
import clsx from 'clsx';
import { AlertTriangle, CalendarClock, CheckCircle2, Clock, Info, Timer } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { Segmented } from '@/components/ui/Segmented';
import { formatClockMinutes, getFertilizerTiersWithDeadline, minutesUntilDeadline, pickTierForDeadline } from '@/catalog/fertilizer';
import { formatDuration } from './duration';
import { useTranslation } from 'react-i18next';
import { deadlineAt, formatDeadlineFinish, isDeadlineTier, MAX_DEADLINE_TIER_MINUTES } from './fertilizerDeadline';

const DEADLINE_CLOCK_OPTIONS = Array.from({ length: 48 }, (_, index) => formatClockMinutes(index * 30));

const DEADLINE_OFFSET_DELTAS = [
  { label: '-1h', minutes: -60 },
  { label: '+1h', minutes: 60 },
  { label: '+30m', minutes: 30 },
  { label: '+4h', minutes: 240 },
] as const;

export function DeadlinePlanner({ plantingLevel, now, deadline, onDeadlineChange, currentBags, onPickBags }: {
  plantingLevel: number;
  now: Date;
  deadline: Date;
  onDeadlineChange: (value: Date) => void;
  currentBags: number;
  onPickBags: (bags: number) => void;
}) {
  const { t } = useTranslation();
  const tiers = useMemo(
    () => getFertilizerTiersWithDeadline(plantingLevel, now, deadline).filter(isDeadlineTier),
    [plantingLevel, now, deadline],
  );
  const available = minutesUntilDeadline(now, deadline);
  const recommended = pickTierForDeadline(tiers);
  const current = tiers.find((tier) => tier.bags === currentBags) ?? null;
  const maxTierMinutes = tiers[tiers.length - 1]?.minutes ?? MAX_DEADLINE_TIER_MINUTES;
  const allTiersFit = tiers.length > 0 && tiers.every((tier) => tier.status.fits);

  const clock = formatClockMinutes(deadline.getHours() * 60 + deadline.getMinutes());
  const isTomorrow = deadline.toDateString() !== now.toDateString() && deadline > now;
  const progressPct = available !== null ? Math.min(100, Math.max(4, Math.round((available / MAX_DEADLINE_TIER_MINUTES) * 100))) : 0;

  const clockOptions = useMemo(() => {
    const list = DEADLINE_CLOCK_OPTIONS.includes(clock) ? DEADLINE_CLOCK_OPTIONS : [clock, ...DEADLINE_CLOCK_OPTIONS];
    return list.map((value) => ({ value, label: value }));
  }, [clock]);

  const shiftDeadline = (deltaMinutes: number) => {
    const next = new Date(deadline);
    next.setMinutes(next.getMinutes() + deltaMinutes);
    if (next >= deadlineAt(now, '00:00', 'today') && next <= deadlineAt(now, '23:59', 'tomorrow')) {
      onDeadlineChange(next);
    }
  };

  const quickPresets = [
    { value: '12:00', display: '12:00', label: t('cropWorkbench.deadlinePresetNoon') },
    { value: '00:00', display: '24:00', label: t('cropWorkbench.deadlinePresetMidnight') },
    { value: '08:00', display: '08:00', label: t('cropWorkbench.deadlinePresetMorning') },
    { value: '16:30', display: '16:30', label: t('cropWorkbench.deadlinePresetAfternoon') },
  ];

  return (
    <div className="mp-surface min-w-0 max-w-full overflow-hidden" data-fertilizer-deadline>
      <div className="flex items-center gap-2 border-b border-border/70 bg-bg-secondary/60 px-4 py-2.5">
        <Timer className="h-4 w-4 shrink-0 text-accent" />
        <h3 className="text-sm font-semibold text-text-primary">{t('cropWorkbench.deadlinePanelTitle')}</h3>
      </div>

      <div className="space-y-4 p-4">
        <div className="grid grid-cols-1 gap-4 @[680px]:grid-cols-2 @[680px]:divide-x @[680px]:divide-border/70">
          <div className="min-w-0 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-text-primary">
                <Clock className="h-3.5 w-3.5 text-accent" />
                {t('cropWorkbench.deadlineTitle')}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-accent/12 px-2 py-0.5 text-micro font-semibold text-accent">
                <Clock className="h-3 w-3" />
                {isTomorrow
                  ? t('cropWorkbench.deadlineBadgeTomorrow', { time: clock })
                  : t('cropWorkbench.deadlineBadgeToday', { time: clock })}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <SelectDropdown
                ariaLabel={t('cropWorkbench.deadlineLabel')}
                value={clock}
                onChange={(value) => onDeadlineChange(deadlineAt(now, value, isTomorrow ? 'tomorrow' : 'today'))}
                align="start"
                minMenuWidth={140}
                className="min-w-[140px] flex-1"
                triggerClassName="!h-9 !rounded-lg !border-border !bg-bg-secondary !px-3 !text-sm !font-semibold !text-text-primary tabular-nums"
                options={clockOptions}
              />
              <Segmented<'today' | 'tomorrow'>
                ariaLabel={t('cropWorkbench.deadlineDayLabel')}
                semantic="toggle"
                size="sm"
                options={[
                  { value: 'today', label: t('cropWorkbench.deadlineDayToday') },
                  { value: 'tomorrow', label: t('cropWorkbench.deadlineDayTomorrow') },
                ]}
                value={isTomorrow ? 'tomorrow' : 'today'}
                onChange={(day) => onDeadlineChange(deadlineAt(now, clock, day))}
              />
            </div>
          </div>

          <div className="min-w-0 space-y-2.5 @[680px]:pl-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-text-primary">
                <Timer className="h-3.5 w-3.5 text-accent" />
                {t('cropWorkbench.deadlineStatusTitle')}
              </span>
              <span
                className={clsx(
                  'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-micro font-semibold',
                  allTiersFit
                    ? 'bg-success/15 text-success'
                    : recommended
                      ? 'bg-accent/12 text-accent'
                      : 'bg-warning/15 text-warning',
                )}
              >
                {allTiersFit ? (
                  <>
                    <CheckCircle2 className="h-3 w-3" />
                    {t('cropWorkbench.deadlineStatusPlenty', { max: formatDuration(maxTierMinutes, t) })}
                  </>
                ) : recommended ? (
                  <>
                    <CheckCircle2 className="h-3 w-3" />
                    {t('cropWorkbench.deadlineStatusPartial', { bags: recommended.bags })}
                  </>
                ) : (
                  <>
                    <AlertTriangle className="h-3 w-3" />
                    {t('cropWorkbench.deadlineStatusTight')}
                  </>
                )}
              </span>
            </div>
            {available !== null && (
              <div className="space-y-2">
                <div className="text-sm font-bold text-text-primary tabular-nums">
                  {t('cropWorkbench.deadlineRemaining', { time: formatDuration(available, t) })}
                </div>
                <div className="relative h-2 w-full rounded-full bg-bg-secondary">
                  <div
                    className={clsx(
                      'h-full rounded-full transition-all',
                      recommended ? 'bg-accent' : 'bg-warning',
                    )}
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="space-y-2 border-t border-border/70 pt-3">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-text-primary">
            <CalendarClock className="h-3.5 w-3.5 text-accent" />
            <span>{t('cropWorkbench.deadlinePresetsTitle')}</span>
          </div>
          <div className="flex flex-wrap items-stretch gap-2">
            {quickPresets.map((preset) => (
              <button
                key={preset.value}
                type="button"
                onClick={() => onDeadlineChange(deadlineAt(now, preset.value))}
                className={clsx(
                  'flex min-w-[92px] flex-col items-center justify-center rounded-xl border px-3 py-1.5 text-center transition-colors',
                  deadline.getTime() === deadlineAt(now, preset.value).getTime()
                    ? 'border-accent bg-accent/12 text-text-primary'
                    : 'border-border bg-bg-secondary/70 text-text-primary hover:border-accent/60',
                )}
              >
                <span className="text-xs font-bold tabular-nums">{preset.display}</span>
                <span className="mt-0.5 text-micro text-text-secondary">{preset.label}</span>
              </button>
            ))}
            {DEADLINE_OFFSET_DELTAS.map((delta) => (
              <button
                key={delta.label}
                type="button"
                onClick={() => shiftDeadline(delta.minutes)}
                className="flex min-w-[52px] items-center justify-center rounded-xl border border-border bg-bg-secondary/70 px-2.5 py-1.5 text-xs font-bold text-text-primary tabular-nums transition-colors hover:border-accent/60 hover:bg-accent/10"
              >
                {delta.label}
              </button>
            ))}
          </div>
        </div>

        {recommended && available !== null ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-accent/25 bg-accent/8 px-3 py-2 text-xs text-text-primary">
            <div className="flex min-w-0 items-center gap-2">
              <Info className="h-4 w-4 shrink-0 text-accent" />
              <span className="leading-relaxed">
                {t('cropWorkbench.deadlineTip', {
                  time: formatDuration(available, t),
                  bags: recommended.bags,
                  ferment: formatDuration(recommended.minutes, t),
                  finish: formatDeadlineFinish(recommended.status, t),
                })}
              </span>
            </div>
            {currentBags !== recommended.bags && (
              <Button size="sm" variant="secondary" onClick={() => onPickBags(recommended.bags)}>
                {t('cropWorkbench.deadlineUseRecommended', { bags: recommended.bags })}
              </Button>
            )}
          </div>
        ) : (
          <div className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/10 px-3 py-2 text-xs text-text-primary">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <span>{t('cropWorkbench.deadlineNoFit')}</span>
          </div>
        )}

        <div className="grid grid-cols-2 gap-1.5 @[520px]:grid-cols-3 @[760px]:grid-cols-4 @[1000px]:grid-cols-5">
          {tiers.map((tier) => (
            <button
              key={tier.bags}
              type="button"
              onClick={() => onPickBags(tier.bags)}
              className={clsx(
                'min-w-0 rounded-lg border px-2 py-1 text-left text-xs transition-colors',
                tier.bags === currentBags
                  ? 'border-accent bg-accent/15'
                  : 'border-border bg-bg-primary hover:border-accent/60',
              )}
            >
              <span className="flex min-w-0 items-center gap-1">
                <span className="shrink-0 font-semibold text-text-primary">
                  {t('cropWorkbench.bagsCount', { count: tier.bags })}
                </span>
                {recommended?.bags === tier.bags && (
                  <span className="shrink-0 rounded bg-success/15 px-1 text-micro font-bold text-text-primary">
                    {t('cropWorkbench.deadlineRecommended')}
                  </span>
                )}
              </span>
              <span className={clsx('mt-0.5 block break-words', tier.status.fits ? 'text-success' : 'text-warning')}>
                {tier.status.fits
                  ? t('cropWorkbench.deadlineFinishBy', { time: formatDeadlineFinish(tier.status, t) })
                  : t('cropWorkbench.deadlineMisses', { time: formatDeadlineFinish(tier.status, t) })}
              </span>
            </button>
          ))}
        </div>

        {current && !current.status.fits && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-warning/35 bg-warning/10 px-3 py-2 text-xs text-text-primary">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              {t('cropWorkbench.deadlineCurrentMisses', {
                bags: currentBags,
                time: formatDeadlineFinish(current.status, t),
                deadline: t(isTomorrow ? 'cropWorkbench.deadlineBadgeTomorrow' : 'cropWorkbench.deadlineBadgeToday', { time: clock }),
              })}
            </span>
            {recommended && (
              <Button size="sm" variant="secondary" onClick={() => onPickBags(recommended.bags)}>
                {t('cropWorkbench.deadlineUseRecommended', { bags: recommended.bags })}
              </Button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
