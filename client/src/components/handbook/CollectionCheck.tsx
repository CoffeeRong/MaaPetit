import clsx from 'clsx';
import { Check } from 'lucide-react';

export function CollectionCheck({
  checked,
  label,
  onToggle,
  tooltip = label,
  compact = false,
  className,
}: {
  checked: boolean;
  label: string;
  tooltip?: string;
  compact?: boolean;
  onToggle: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={checked}
      aria-label={label}
      data-mp-tooltip={tooltip}
      onClick={onToggle}
      className={clsx(
        className,
        compact ? 'size-5 rounded-full' : 'w-[26px] h-[26px] rounded-full',
        'inline-flex items-center justify-center shrink-0 transition-colors cursor-pointer',
        checked
          ? 'mp-checkbox-checked shadow-[0_2px_6px_rgba(0,0,0,0.22)]'
          : 'bg-bg-elevated border border-border text-text-muted hover:border-accent hover:text-text-primary shadow-[0_1px_3px_rgba(15,23,42,0.08)] dark:border-border-strong dark:shadow-[0_2px_6px_rgba(0,0,0,0.35)]',
      )}
    >
      <Check size={compact ? 11 : 14} strokeWidth={2.6} />
    </button>
  );
}
