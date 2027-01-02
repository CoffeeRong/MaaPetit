import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import {
  Bug, CircleCheck, CookingPot, EyeOff, Fish, Gift, Globe2, Hammer, Heart, House,
  Landmark, Orbit, Sailboat, Shell, Shirt, ShoppingBag, Sofa, Sprout, Users,
  type LucideIcon,
} from 'lucide-react';
import { GAME_ICONS } from '@/assets/gameIcons';
import { isSecret } from '@/catalog/footprints';
import { type HandbookLayout } from '@/components/ui/HandbookUI';
import { type Row } from '@/records/footprints';
import { cardReward } from '@/records/footprintBrowse';

const symbols: Record<number, LucideIcon> = {
  1: Fish, 2: Bug, 3: Shell, 4: Hammer, 5: Globe2, 6: ShoppingBag, 7: Shirt, 8: Sprout,
  9: CookingPot, 10: Heart, 11: Sailboat, 12: Users, 13: Landmark, 14: Orbit, 15: House, 16: Sofa,
};
const colors = [
  'text-cyan-700 bg-cyan-500/10 dark:text-cyan-300',
  'text-indigo-700 bg-indigo-500/10 dark:text-indigo-300',
  'text-emerald-700 bg-emerald-500/10 dark:text-emerald-300',
  'text-rose-700 bg-rose-500/10 dark:text-rose-300',
  'text-amber-700 bg-amber-500/10 dark:text-amber-300',
  'text-violet-700 bg-violet-500/10 dark:text-violet-300',
];

export function GroupIcon({ group, size = 18 }: { group: number; size?: number }) {
  const Icon = symbols[group];
  if (!Icon) return <img src={GAME_ICONS.footprint} width={size} height={size} alt="" />;
  return <Icon aria-hidden size={size} strokeWidth={1.8} />;
}

export function Reward({ points, luca }: { points: number; luca: number }) {
  const { t } = useTranslation();
  return <span className="inline-flex shrink-0 items-center gap-2 font-semibold tabular-nums">
    <span className="inline-flex items-center gap-1 text-amber-700 dark:text-amber-300" data-mp-tooltip={t('footprints.points')}>
      <img src={GAME_ICONS.footprint} className="size-4" alt={t('footprints.points')} />{points}
    </span>
    <span className="inline-flex items-center gap-1 text-text-primary" data-mp-tooltip={t('footprints.luca')}>
      <img src={GAME_ICONS.luca} className="size-4" alt={t('footprints.luca')} />{luca}
    </span>
  </span>;
}

export function FootprintCard({ row, layout, color, select }: {
  row: Row; layout: HandbookLayout; color: number; select: () => void;
}) {
  const { t } = useTranslation();
  const { item, card, status, reward, gap } = row;
  const line = layout === 'list';
  const ready = status === 'ready';
  const prize = cardReward(row);
  const statusLabel = <span className={clsx('inline-flex items-center gap-1 whitespace-nowrap text-caption',
    ready ? 'text-accent' : status === 'stamped' ? 'text-success' : status === 'review' ? 'text-warning' : 'text-text-secondary')}>
    {ready && <Gift size={13} />}{status === 'stamped' && <CircleCheck size={13} />}
    {t('footprints.status.' + status)}
  </span>;
  return <button type="button" data-footprint={item.key} onClick={select}
    className={clsx('min-w-0 items-center gap-x-3 gap-y-2 rounded-panel border border-border bg-bg-elevated px-3.5 py-3 text-left text-body shadow-[var(--mp-card-shadow)] transition-colors hover:border-border-strong focus-visible:outline-accent',
      !line && 'grid grid-cols-[auto_minmax(0,1fr)]', line && 'flex flex-wrap !py-2 @min-[680px]:grid @min-[680px]:grid-cols-[auto_minmax(165px,1.8fr)_minmax(104px,1fr)_minmax(124px,1.1fr)_136px]')}>
    <span className={clsx('relative flex shrink-0 flex-col items-center justify-center gap-1 rounded-lg', colors[color], line ? 'size-11' : 'size-[68px]')}>
      {!line && isSecret(item) && <span className="absolute -right-1 -top-1 rounded-full border border-border bg-bg-elevated p-0.5"
        data-mp-tooltip={t('footprints.secret')}><EyeOff size={12} aria-label={t('footprints.secret')} /></span>}
      <GroupIcon group={item.group_no} size={line ? 23 : 28} />
      {!line && <span className="text-caption font-medium">{item.group}</span>}
    </span>
    <span className="min-w-0 flex-1 space-y-1">
      <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <strong className="text-body text-text-primary">{item.title}</strong>
        {!line && statusLabel}
        {line && isSecret(item) && <span className="mp-pill mp-pill-sm mp-pill-neutral">{t('footprints.secret')}</span>}
      </span>
      <span className="block text-caption text-text-secondary">{item.metric}</span>
      {!line && <span className="flex items-center gap-1.5 text-caption tabular-nums text-text-secondary">
        <span className="flex min-w-0 grow gap-1" aria-hidden>
          {item.tiers.map(level => <span key={level.tier} className={clsx('h-1.5 flex-1 rounded-full',
            level.tier > (card?.cleared ?? 0) ? 'bg-border' : status === 'stamped' ? 'bg-success' : 'bg-accent')} />)}
        </span>
        {card ? card.cleared : '?'}/{item.tiers.length}
      </span>}
    </span>
    {line && <span className="flex flex-col items-start text-caption text-text-secondary">
      {statusLabel}<span>{item.group} · {card ? card.cleared : '?'}/{item.tiers.length}</span>
    </span>}
    <span className={clsx('flex items-center justify-between gap-2 text-caption text-text-secondary tabular-nums',
      line ? 'w-full @min-[680px]:contents' : 'col-span-2 flex-wrap')}>
      {gap !== null && reward ? <span>{card?.current} / {reward.target}
        <b className="ml-2 text-accent">{t('footprints.left', { count: gap })}</b></span>
        : <span>{status === 'stamped' ? card?.stamp : ready ? (card?.stage ? t('footprints.stage', { count: card.stage }) : t('footprints.unresolved')) : item.road}</span>}
      <span className="inline-flex flex-wrap items-center justify-end gap-1">
        {status === 'stamped' ? t('footprints.noNext') : prize && <>
          {prize.kind !== 'ready' && <span>{t('footprints.' + prize.kind)}</span>}
          <Reward points={prize.level.footprints} luca={prize.level.luca} />
        </>}
      </span>
    </span>
  </button>;
}
