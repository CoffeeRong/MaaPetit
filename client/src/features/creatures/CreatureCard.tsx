import clsx from 'clsx';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { handbookName } from '@/catalog/gameNames';
import type { Creature } from '@/catalog/handbookCreatures';
import { creatureCardInfo } from '@/components/items/creatureCardInfo';
import { CreatureThumb, CreatureWhen } from '@/components/items/CreatureThumb';

interface Props {
  reactions?: ReactNode;
  item: Creature;
  /** null 是不知道 */
  checked: boolean | null;
  onOpen: (id: string) => void;
  onToggle: (id: string) => void;
  slot?: number;
  compact?: boolean;
}

/** Grid and game album share the same card. Only album slots carry a number and a missing marker. */
export function CreatureCard({ item, checked, onOpen, onToggle, slot, reactions, compact = false }: Props) {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const name = handbookName(item.names, language);
  const label = (key: string) => t(`handbook.labels.${key}`, { defaultValue: key });
  const album = slot !== undefined;
  const number = album && (
    <span className="absolute -top-2 left-2 rounded-xs border border-border bg-bg-elevated px-1.5 text-xs font-semibold tabular-nums text-text-secondary">
      {String(slot).padStart(2, '0')}
    </span>
  );
  const { locText } = creatureCardInfo(item, language, t);

  return (
    <article
      data-creature-card={item.id}
      className={clsx(
        'relative @container min-w-0 rounded-panel border border-border bg-bg-elevated shadow-[var(--mp-card-shadow)] hover:border-border-strong transition-colors flex flex-col',
        album ? 'pt-4 pb-2.5 px-2.5 @[1400px]:px-3.5' : 'px-3.5 py-3',
      )}
    >
      {/* 图鉴里没收集的标「缺失」；收集状态看图标亮不亮，点图标切换 */}
      {album && checked === false && (
        <span className="absolute -top-2 right-2 max-w-[calc(100cqi-38px)] truncate rounded-xs border border-border bg-bg-elevated px-1.5 text-caption font-semibold text-accent">
          {label('missing')}
        </span>
      )}
      {compact ? (
        <div className="flex flex-1 flex-col items-center gap-1">
          <CreatureThumb plain item={item} checked={checked} onToggle={() => onToggle(item.id)} className="" />
          <button type="button" onClick={() => onOpen(item.id)} className="flex flex-col items-center gap-1 text-sm font-semibold text-text-primary [overflow-wrap:anywhere] after:absolute after:inset-0 after:rounded-panel">
            {number}{name}
            <span className="text-xs font-normal text-text-secondary">{label(item.habitat)}</span>
          </button>
          {reactions}
        </div>
      ) : (
        <div className="flex min-w-0 flex-1 flex-col items-center gap-1.5 @[145px]:flex-row @[145px]:gap-2 @[190px]:gap-3">
          <CreatureThumb item={item} checked={checked} onToggle={() => onToggle(item.id)} className="size-[72px] p-1 @[145px]:@max-[190px]:size-[52px]" />
          <div className="flex min-w-0 max-w-full flex-1 flex-col items-center gap-1 @[145px]:items-start [overflow-wrap:anywhere]">
            <button
              type="button"
              onClick={() => onOpen(item.id)}
              className={clsx(
                'text-body font-bold text-text-primary max-w-full @[145px]:text-left after:absolute after:inset-0 after:rounded-panel',
                !album && 'truncate',
              )}
            >
              {number}{name}
            </button>
            <span className="text-caption text-text-secondary text-center @[145px]:text-left">{locText}</span>
            {reactions}
            <span className="flex flex-wrap items-center justify-center gap-x-2 gap-y-0.5 text-caption tabular-nums text-text-secondary @[145px]:justify-start">
              <span>{item.price !== null ? t('handbook.coinsAmount', { price: item.price }) : '—'}</span>
              <CreatureWhen item={item} />
            </span>
          </div>
        </div>
      )}
    </article>
  );
}
