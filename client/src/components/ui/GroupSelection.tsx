import clsx from 'clsx';
import { CheckboxMark } from './TriStateCheckbox';

interface GroupSelectionProps {
  label: string;
  selected: number;
  total: number;
  selectLabel: string;
  clearLabel: string;
  onChange: (enabled: boolean) => void;
}

export function GroupSelection({
  label, selected, total, selectLabel, clearLabel, onChange,
}: GroupSelectionProps) {
  const all = total > 0 && selected === total;
  const mixed = selected > 0 && !all;
  const action = all ? clearLabel : selectLabel;
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={mixed ? 'mixed' : all}
      aria-label={`${label} · ${selected}/${total}`}
      data-mp-tooltip={action}
      disabled={total === 0}
      onClick={() => onChange(!all)}
      className={clsx(
        'inline-flex h-8 shrink-0 items-center gap-2 rounded-md px-2 text-body font-semibold tabular-nums transition-colors enabled:hover:bg-bg-hover enabled:hover:text-text-primary',
        selected > 0 ? 'mp-accent-tint' : 'bg-bg-tertiary text-text-secondary',
      )}
    >
      {selected}/{total}
      <CheckboxMark state={all ? 'on' : mixed ? 'mixed' : 'off'} />
    </button>
  );
}
