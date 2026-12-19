import clsx from 'clsx';
import { RotateCcw } from 'lucide-react';

export interface KeycapButtonProps {
  /** Current formatted key combo display text (e.g. "Ctrl + Shift + F9"). */
  value: string;
  /** True while waiting for keyboard/mouse hotkey capture. */
  recording?: boolean;
  /** Prompt shown during active recording. */
  recordingLabel?: string;
  disabled?: boolean;
  /** Show inline reset icon only when binding differs from its default value. */
  isCustomized?: boolean;
  onStartRecord: () => void;
  onReset?: () => void;
  resetTitle?: string;
  ariaLabel?: string;
  className?: string;
  /** Optional identifier stamped on the record button for scoped mouse-button binding. */
  recordId?: string;
}

export function KeycapButton({
  value,
  recording = false,
  recordingLabel = 'Press key...',
  disabled = false,
  isCustomized = false,
  onStartRecord,
  onReset,
  resetTitle = 'Reset to default',
  ariaLabel,
  className,
  recordId,
}: KeycapButtonProps) {
  return (
    <div className={clsx('inline-flex items-center gap-1.5', className)}>
      {isCustomized && onReset && !recording && (
        <button
          type="button"
          onClick={onReset}
          disabled={disabled}
          data-mp-tooltip={resetTitle}
          aria-label={resetTitle}
          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-text-muted transition-colors hover:bg-bg-hover hover:text-text-primary disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>
      )}
      <button
        type="button"
        data-keycap-record-id={recordId}
        onClick={onStartRecord}
        onAuxClick={(event) => event.preventDefault()}
        disabled={disabled}
        aria-label={ariaLabel}
        aria-pressed={recording}
        className={clsx(
          'inline-flex h-8 min-w-[96px] items-center justify-center rounded-[8px] px-3 font-mono text-xs font-medium tabular-nums transition-all',
          recording
            ? 'border border-accent bg-[var(--mp-accent-soft)] text-accent ring-2 ring-accent/25'
            : 'border border-border-strong bg-[var(--color-kbd-bg,var(--color-bg-elevated))] text-[var(--color-kbd-text,var(--color-text-primary))] hover:border-accent/60',
          disabled && 'opacity-50 cursor-not-allowed',
        )}
      >
        {recording ? recordingLabel : value}
      </button>
    </div>
  );
}
