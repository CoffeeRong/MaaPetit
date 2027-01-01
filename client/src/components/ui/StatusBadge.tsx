import type { ReactNode } from 'react';
import clsx from 'clsx';
import { countText } from '@/utils/uiText';
import { ProgressBar } from './Progress';

export type StatusTone =
  | 'neutral'
  | 'accent'
  | 'success'
  | 'warning'
  | 'danger'
  | 'gold'
  | 'purple'
  | 'radiant';

export interface StatusBadgeProps {
  children: ReactNode;
  tone?: StatusTone;
  dot?: boolean;
  icon?: ReactNode;
  tooltip?: string;
  className?: string;
}

/** Compact read-only status for headers and toolbars. Never used as an action button. */
export function StatusBadge({
  children,
  tone = 'neutral',
  dot = false,
  icon,
  tooltip,
  className,
}: StatusBadgeProps) {
  return (
    <span
      className={clsx('mp-status-badge', `mp-status-${tone}`, className)}
      data-mp-tooltip={tooltip}
    >
      {dot && <span className="mp-status-dot" aria-hidden="true" />}
      {icon}
      <span>{children}</span>
    </span>
  );
}

export interface ProgressSummaryProps {
  label?: string;
  /** null when nobody knows */
  current: number | null;
  total: number;
  showBar?: boolean;
  tooltip?: string;
  className?: string;
}

/** Lightweight numeric progress used beside handbook titles and in compact toolbars. */
export function ProgressSummary({
  label,
  current,
  total,
  showBar = true,
  tooltip,
  className,
}: ProgressSummaryProps) {
  return (
    <span
      className={clsx('mp-progress-summary', className)}
      aria-label={`${label ? `${label} ` : ''}${countText(current)}/${total}`}
      data-mp-tooltip={tooltip}
    >
      {label && <span className="mp-progress-summary-label">{label}</span>}
      <span className="mp-progress-summary-value">
        {countText(current)}
        <span className="mp-progress-summary-total">/{total}</span>
      </span>
      {showBar && <ProgressBar current={current} total={total} className="mp-progress-summary-track" />}
    </span>
  );
}
