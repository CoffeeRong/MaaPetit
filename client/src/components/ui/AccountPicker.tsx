import { useTranslation } from 'react-i18next';
import { Check } from 'lucide-react';
import clsx from 'clsx';

/** 空选择表示跟随游戏账号。手动指定当前 UID 和跟随游戏是两个选项。 */
export function AccountPicker({ accounts, selected, onSelect }: {
  accounts: readonly { key: string; label: string; active: boolean }[];
  selected: string;
  onSelect: (key: string) => void;
}) {
  const { t } = useTranslation();
  if (!accounts.length) return null;
  const options = [
    { key: '', label: t('records.follow'), active: false },
    ...accounts,
  ];
  return <div className="space-y-1" role="group" aria-label={t('records.account')}>
    {options.map(({ key, label, active }) => (
      <button key={key} type="button" className={clsx('flex w-full items-center rounded-md px-2 py-2 gap-2 text-sm hover:bg-bg-hover',
        selected === key ? 'text-accent bg-[var(--mp-accent-soft)]' : 'text-text-primary')}
        aria-pressed={selected === key} onClick={() => onSelect(key)}>
        <Check size={14} className={selected === key ? '' : 'invisible'} />
        <span className="truncate tabular-nums">{label}</span>
        {active && <span className="ml-auto text-caption text-text-secondary">{t('cookingWorkbench.accountActive')}</span>}
      </button>
    ))}
  </div>;
}
