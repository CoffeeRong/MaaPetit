import type { ComponentPropsWithoutRef, ReactNode } from 'react';
import clsx from 'clsx';

type SegmentedButtonProps = Omit<ComponentPropsWithoutRef<'button'>, 'type' | 'aria-pressed'> & {
  active: boolean;
};

export function SegmentedButton({ active, className, ...props }: SegmentedButtonProps) {
  return (
    <button
      {...props}
      type="button"
      aria-pressed={active}
      className={clsx(
        'mp-segmented-item',
        active ? 'is-active text-text-primary' : 'text-text-secondary',
        className,
      )}
    />
  );
}

export interface SegmentedOption<T extends string> {
  value: T;
  label: ReactNode;
  count?: number | string;
  disabled?: boolean;
  title?: string;
}

export interface SegmentedProps<T extends string> {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel?: string;
  size?: 'sm' | 'md';
  className?: string;
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  size = 'md',
  className,
}: SegmentedProps<T>) {
  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={clsx(
        'mp-segmented',
        className,
      )}
    >
      {options.map((option) => {
        const active = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="tab"
            aria-selected={active}
            disabled={option.disabled}
            data-mp-tooltip={option.title}
            onClick={() => {
              if (!option.disabled && !active) onChange(option.value);
            }}
            className={clsx(
              'mp-seg-item',
              size === 'sm' ? '!h-6 !px-2.5 !text-xs' : '!h-7 !px-3 !text-reading',
              active && 'active',
              option.disabled && 'opacity-45 cursor-not-allowed',
            )}
          >
            <span>{option.label}</span>
            {option.count !== undefined && (
              <span className="text-xs font-medium tabular-nums text-text-muted">
                {option.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
