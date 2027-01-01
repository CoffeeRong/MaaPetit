import clsx from 'clsx';

/** Use the counts themselves for completion. Rounding must not turn 1,054/1,055 into 100%. */
export function progressState(current: number | null, total: number) {
  const known = current !== null && total > 0;
  const complete = known && current >= total;
  const percent = known ? Math.max(0, Math.min(100, 100 * current / total)) : 0;
  const displayPercent = percent > 0 && percent < 1 ? '<1' : complete ? 100 : Math.min(99, Math.round(percent));
  return { known, complete, percent, displayPercent };
}

/** A track beside a labelled count is decorative. A standalone bar needs its own label. */
export function ProgressBar({ current, total, className, label }: {
  current: number | null;
  total: number;
  className: string;
  label?: string;
}) {
  const { known, complete, percent } = progressState(current, total);
  return (
    <span className={className} {...(known && label
      ? { role: 'progressbar', 'aria-label': label, 'aria-valuenow': current ?? undefined, 'aria-valuemin': 0, 'aria-valuemax': total }
      : { 'aria-hidden': true })}>
      <span className={clsx('mp-dex-prog-fill', complete && 'ok')} style={{ width: `${percent}%` }} />
    </span>
  );
}
