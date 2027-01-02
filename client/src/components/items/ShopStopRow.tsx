import type { ReactNode } from 'react';
import { Check, Shuffle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { DAILY_PURCHASES, type ShopStop } from '@/records/purchases';
import { Button } from '@/components/ui/Button';
import { NumberInput } from '@/components/ui/FormControls';

export function ShopQuota({ left, change, disabled }: { left: number; change: (value: number) => void; disabled?: boolean }) {
  const { t } = useTranslation();
  return <label className="inline-flex items-center gap-1.5 text-caption text-text-secondary">
    {t('handbook.living.shops.left')}
    <NumberInput value={left} min={0} max={DAILY_PURCHASES} onChange={change} disabled={disabled}
      className="!w-12 !px-1 text-center tabular-nums" />
  </label>;
}

/** 两份清单共用每家店的购买行。物品怎么显示、买完改哪份清单由调用方提供。 */
export function ShopStopRow({ stop, code, renderItem, onBuy, onSkip, boughtHint, number }: {
  stop: ShopStop;
  code: ReactNode;
  renderItem: (id: string) => ReactNode;
  onBuy: () => void;
  onSkip: () => void;
  boughtHint: string;
  number?: number;
}) {
  const { t } = useTranslation();
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2"
      data-wish-shop={number ? undefined : stop.star} data-shopping-shop={number ? stop.star : undefined}>
      <div className="inline-flex items-center gap-2">
        {number && <span className="grid size-6 place-items-center rounded-full bg-[var(--mp-accent-soft)] text-accent text-caption font-bold">{number}</span>}
        {code}
      </div>
      <ul className="flex min-w-[min(180px,100%)] flex-1 flex-wrap items-center gap-x-3 gap-y-1">
        {stop.items.map(({ id, count }) => (
          <li key={id} className="inline-flex min-w-0 max-w-full items-center gap-1 text-sm text-text-primary [overflow-wrap:anywhere]">
            {renderItem(id)}{count > 1 && ` ×${count}`}
          </li>
        ))}
      </ul>
      <div className={number ? 'ms-auto flex flex-wrap items-center gap-1.5' : 'contents'}>
        <Button size="sm" variant={number ? 'primary' : 'secondary'} className={number ? 'order-last' : undefined}
          icon={<Check size={14} />} onClick={onBuy} data-wish-shop-bought tooltip={boughtHint}>
          {t('handbook.living.shops.bought')}
        </Button>
        <Button size="sm" variant={number ? 'quiet' : 'secondary'} icon={<Shuffle size={14} />}
          onClick={onSkip} data-wish-shop-skip tooltip={t('handbook.living.shops.skipHint')}>
          {t('handbook.living.shops.skip')}
        </Button>
      </div>
    </li>
  );
}
