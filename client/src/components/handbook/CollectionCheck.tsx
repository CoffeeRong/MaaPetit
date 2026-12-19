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
        'inline-flex items-center justify-center shrink-0 transition-colors cursor-pointer shadow-[var(--mp-shadow-thumb)]',
        checked
          ? 'mp-checkbox-checked'
          : 'bg-bg-elevated border border-border text-text-muted hover:border-border-strong hover:text-text-primary dark:border-border-strong',
      )}
    >
      <Check size={compact ? 11 : 14} strokeWidth={2.6} />
    </button>
  );
}
