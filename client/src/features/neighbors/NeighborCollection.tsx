import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { daysUntilBirthday, handbookName, neighborText } from '@/catalog/gameNames';
import type { neighbors } from '@/catalog/handbookNeighbors';
import { CollectIcon } from '@/components/items/CollectIcon';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { isMarked } from '@/records/marks';
import { foundCount, type MetNeighbors, type NeighborsFound } from '@/records/neighbors';

type NeighborItem = (typeof neighbors)[number];

interface NeighborCollectionViewProps {
  items: readonly NeighborItem[];
  known: MetNeighbors;
  language: string;
  /** 解锁过哪些喜好；还没读到记录时没有 */
  found: NeighborsFound | undefined;
  onSelect: (id: string) => void;
  onToggle: (id: string) => void;
}

/** 解锁了几条喜好；没有记录的不写 */
function FoundBadge({ neighbor, found }: { neighbor: NeighborItem; found: NeighborsFound | undefined }) {
  const { t } = useTranslation();
  const counted = foundCount(neighbor, found?.[neighbor.id]);
  return counted && (
    <span className="mp-badge mp-badge-neutral shrink-0 font-medium text-text-secondary tabular-nums" data-neighbor-found={neighbor.id}>
      {t('handbook.giftsFound', counted)}
    </span>
  );
}

/** 头像切换已结识，名字打开详情 */
function MetIcon({ id, label, known: { met }, onToggle, className, children }: Pick<NeighborCollectionViewProps, 'known' | 'onToggle'> & {
  id: string;
  label: string;
  className: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <CollectIcon checked={isMarked(met, id)} label={`${t('handbook.markMet')} · ${label}`} onToggle={() => onToggle(id)} className={className}>
      {children}
    </CollectIcon>
  );
}

export function NeighborListView({ items, known, language, found, onSelect, onToggle }: NeighborCollectionViewProps) {
  const { t } = useTranslation();
  return (
    <div className="@container w-full" data-neighbor-list-stage="true">
      <div className="hidden @[940px]:grid @[940px]:grid-cols-[240px_minmax(0,1fr)_200px_116px] @[1120px]:grid-cols-[268px_minmax(0,1fr)_224px_128px] @[1400px]:grid-cols-[300px_minmax(0,1fr)_252px_142px] items-center gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5 px-3.5 @[1120px]:px-4 @[1400px]:px-5 pt-0.5 pb-1.5 text-caption font-semibold text-text-muted">
        <span>{t('handbook.neighborColNeighbor')}</span>
        <span>{t('handbook.neighborColHobbies')}</span>
        <span>{t('handbook.signatureRecipe')}</span>
        <span className="text-right">{t('handbook.neighborColBirthday')}</span>
      </div>
      <div className="flex flex-col gap-3.5 @[940px]:gap-2 pt-2 pr-2 @[940px]:pt-0 @[940px]:pr-0">
        {items.map((item) => {
          const displayName = handbookName(item.names, language);
          const recipeName = handbookName(item.recipe.names, language);
          const hobbiesText = item.hobbies.slice(0, 2).map((hobby) => neighborText(hobby, language)).join(' · ');
          const daysLeft = daysUntilBirthday(item.birthday.month, item.birthday.day);
          return (
            <article
              key={item.id}
              data-neighbor-list-row={item.id}
              className="relative min-w-0 mp-surface hover:border-border-strong transition-colors py-3.5 px-4 @[940px]:py-2.5 @[940px]:px-3.5 @[1120px]:px-4 @[1400px]:px-5 flex flex-col gap-3 @[940px]:grid @[940px]:grid-cols-[240px_minmax(0,1fr)_200px_116px] @[1120px]:grid-cols-[268px_minmax(0,1fr)_224px_128px] @[1400px]:grid-cols-[300px_minmax(0,1fr)_252px_142px] @[940px]:items-center @[940px]:gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5"
            >
              <div className="flex items-start gap-4 @[940px]:gap-3 min-w-0">
                <MetIcon
                  id={item.id}
                  label={displayName}
                  known={known}
                  onToggle={onToggle}
                  className="w-[72px] h-[72px] p-1 @[940px]:w-[50px] @[940px]:h-[50px] @[1120px]:w-[54px] @[1120px]:h-[54px] @[1400px]:w-[58px] @[1400px]:h-[58px] @[940px]:p-[3px] rounded-full shrink-0 bg-bg-panel border border-border/70 inline-flex items-center justify-center overflow-hidden"
                >
                  <HandbookItemIcon name={item.names['zh-CN']} size={64} rounded className="!w-full !h-full" />
                </MetIcon>
                <div className="flex-1 min-w-0 pt-[1px] flex flex-col gap-[5px]">
                  <button
                    type="button"
                    onClick={() => onSelect(item.id)}
                    className="text-heading @[940px]:text-heading font-bold @[940px]:leading-5 text-text-primary pr-3.5 @[940px]:pr-0 truncate text-left after:absolute after:inset-0 after:rounded-panel"
                  >
                    {displayName}
                  </button>
                  <div className="flex flex-wrap items-center gap-1">
                    <span className="mp-badge mp-badge-neutral font-medium text-text-secondary">
                      {neighborText(item.nickname, language)}
                    </span>
                    <FoundBadge neighbor={item} found={found} />
                    <span className="inline-flex @[940px]:hidden items-center px-[5px] py-[1.5px] rounded-xs bg-bg-panel text-caption font-medium text-text-secondary tabular-nums">
                      {t('handbook.birthday', item.birthday)}
                    </span>
                    <span
                      data-neighbor-l2-countdown={item.id}
                      className="inline-flex @[940px]:hidden items-center px-[5px] py-[1.5px] rounded-xs bg-[var(--mp-accent-soft)] text-caption font-medium text-accent tabular-nums"
                    >
                      {daysLeft ? t('handbook.daysUntil', { count: daysLeft }) : t('handbook.today')}
                    </span>
                  </div>
                </div>
              </div>

              <div className="hidden @[940px]:flex items-center min-w-0">
                <span className="mp-pill neutral !rounded-xs !h-6 !px-2 !text-caption truncate max-w-full">
                  {hobbiesText}
                </span>
              </div>

              <div className="hidden @[940px]:flex items-center gap-1.5 min-w-0">
                <span className="inline-flex items-center gap-1.5 h-6 px-2 rounded-xs border border-border bg-bg-canvas text-caption font-medium text-text-primary max-w-full">
                  <HandbookItemIcon name={item.recipe.names['zh-CN']} size={16} />
                  <span className="truncate">{recipeName}</span>
                </span>
              </div>

              <div className="hidden @[940px]:flex flex-col items-end gap-0.5 tabular-nums whitespace-nowrap">
                <span className="text-body font-semibold text-text-primary">{t('handbook.birthday', item.birthday)}</span>
                <span className="text-caption text-text-muted">
                  {daysLeft ? t('handbook.daysUntil', { count: daysLeft }) : t('handbook.today')}
                </span>
              </div>

              <div className="mt-auto pt-1.5 flex @[940px]:hidden items-center justify-between gap-2 text-caption leading-4 text-text-muted">
                <span className="inline-flex items-center gap-1.5 min-w-0 text-text-primary font-medium">
                  <HandbookItemIcon name={item.recipe.names['zh-CN']} size={16} />
                  <span className="truncate">{recipeName}</span>
                </span>
                <span className="mp-pill neutral !rounded-xs !h-6 !px-2 !text-caption truncate max-w-[55%]">
                  {hobbiesText}
                </span>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}

export function NeighborGridView({ items, known, language, found, onSelect, onToggle }: NeighborCollectionViewProps) {
  const { t } = useTranslation();
  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(285px,1fr))] gap-4 pt-2 pr-2 items-stretch" data-neighbor-grid="true">
      {items.map((item) => {
        const displayName = handbookName(item.names, language);
        const recipeName = handbookName(item.recipe.names, language);
        const hobbiesText = item.hobbies.slice(0, 2).map((hobby) => neighborText(hobby, language)).join(' · ');
        const daysLeft = daysUntilBirthday(item.birthday.month, item.birthday.day);
        return (
          <article
            key={item.id}
            data-neighbor-card={item.id}
            className="relative @container min-w-0 mp-surface py-3.5 px-[clamp(14px,5cqi,18px)] hover:border-border-strong transition-colors flex flex-col gap-3"
          >
            <div className="flex items-start gap-[clamp(16px,5.5cqi,20px)] min-w-0">
              <MetIcon
                id={item.id}
                label={displayName}
                known={known}
                onToggle={onToggle}
                className="w-[72px] h-[72px] rounded-full p-1 bg-bg-panel border border-border/70 shrink-0 inline-flex items-center justify-center overflow-hidden"
              >
                <HandbookItemIcon name={item.names['zh-CN']} size={64} rounded />
              </MetIcon>
              <div className="flex-1 min-w-0 min-h-[72px] pt-[1px] flex flex-col gap-[5px]">
                <div className="flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelect(item.id)}
                    className="min-w-0 text-heading font-bold text-text-primary truncate text-left after:absolute after:inset-0 after:rounded-panel"
                  >
                    {displayName}
                  </button>
                  <FoundBadge neighbor={item} found={found} />
                </div>
                <div className="flex items-center gap-1 whitespace-nowrap overflow-hidden min-w-0">
                  <span className="mp-badge mp-badge-neutral font-medium text-text-secondary min-w-0 truncate">
                    {neighborText(item.nickname, language)}
                  </span>
                  <span className="mp-badge mp-badge-neutral font-medium text-text-secondary shrink-0 tabular-nums">
                    {t('handbook.birthday', item.birthday)}
                  </span>
                </div>
                <div className="flex items-center min-h-[22px]">
                  <span className="mp-pill neutral !h-[22px] !rounded-xs !px-2 !text-caption truncate max-w-full">
                    {hobbiesText}
                  </span>
                </div>
              </div>
            </div>

            <div className="mt-auto pt-1.5 flex items-center justify-between gap-2 text-caption leading-4 text-text-muted">
              <span className="inline-flex items-center gap-1.5 min-w-0 text-text-primary font-medium">
                <HandbookItemIcon name={item.recipe.names['zh-CN']} size={18} />
                <span className="truncate">{recipeName}</span>
              </span>
              <span className="shrink-0 tabular-nums whitespace-nowrap">
                {daysLeft ? t('handbook.daysUntil', { count: daysLeft }) : t('handbook.today')}
              </span>
            </div>
          </article>
        );
      })}
    </div>
  );
}
