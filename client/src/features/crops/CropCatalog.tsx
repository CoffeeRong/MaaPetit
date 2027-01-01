import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Award, Sprout } from 'lucide-react';
import clsx from 'clsx';
import { CROP_CATALOG } from '@/catalog/cropPlanting';
import { cropDetails } from '@/catalog/handbookCrops';
import { matchesHandbookQuery } from '@/catalog/gameNames';
import { cropSummary, countMarked, isMarked, matchesProgress } from '@/records/marks';
import { countText } from '@/utils/uiText';
import { CollectIcon, CollectIconHint } from '@/components/items/CollectIcon';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { HandbookChoice, HandbookLayoutToggle, HandbookSearch, type HandbookLayout, type ProgressFilter } from '@/components/ui/HandbookUI';
import { DisclosureChevron } from '@/components/ui/Disclosure';
import { useCropLabels } from './useCropLabels';
import { ProgressPanel } from './ProgressPanel';
import type { useCropProgress } from './useCropProgress';

/** 作物图标：有普通果实的作物点图标切换「已种植」，没有的只显示图标 */
function CropIcon({ fruitId, planted, label, onToggle, className, children }: {
  fruitId: number | undefined;
  planted: boolean | null;
  label: string;
  onToggle: (fruitId: number) => void;
  className: string;
  children: ReactNode;
}) {
  if (fruitId === undefined) return <div className={className}>{children}</div>;
  return (
    <CollectIcon checked={planted} label={label} onToggle={() => onToggle(fruitId)} className={className}>
      {children}
    </CollectIcon>
  );
}

function CropBadges({ crop, owned }: { crop: (typeof CROP_CATALOG)[number]; owned: number | null }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className={clsx('mp-badge font-semibold', crop.singleDay ? 'mp-badge-accent' : 'mp-badge-neutral')}>
        {crop.singleDay ? t('cropWorkbench.tag1Day') : t('cropWorkbench.tagMulti')}
      </span>
      <span className="mp-badge mp-badge-accent font-semibold tabular-nums">
        {countText(owned)}/{crop.fruits.length}
      </span>
    </div>
  );
}

export function useCatalogFilters() {
  const [query, setQuery] = useState('');
  const [layout, setLayout] = useState<HandbookLayout>('grid');
  const [progressFilter, setProgressFilter] = useState<ProgressFilter>('all');
  return { query, setQuery, layout, setLayout, progressFilter, setProgressFilter };
}

export function CropCatalog({ filters, progress, onDetail }: {
  filters: ReturnType<typeof useCatalogFilters>;
  progress: ReturnType<typeof useCropProgress>;
  onDetail: (seedId: number) => void;
}) {
  const { t, cropName, cycleTextFor } = useCropLabels();
  const { ownedFruits, toggleOwnedFruit: onToggle, codexPanel, togglePanel, plantingLevel } = progress;
  const { query, setQuery, layout, setLayout, progressFilter, setProgressFilter } = filters;

  const rows = CROP_CATALOG.map(crop => {
    const detail = cropDetails[crop.seedId];
    const fruitId = detail?.fruits.normal;
    return {
      crop,
      fruitId,
      // 没有普通果实的作物种没种过都不算
      planted: fruitId !== undefined && isMarked(ownedFruits, fruitId),
      name: cropName(crop),
      cycleText: cycleTextFor(crop),
      formsOwned: countMarked(ownedFruits, crop.fruits.map(f => f.id)),
      matches: matchesHandbookQuery(query, crop.name, detail?.enName, detail?.twName),
    };
  });
  const plantedCount = ownedFruits && rows.filter(row => row.planted).length;
  const visibleCrops = rows.filter(row => row.matches && matchesProgress(progressFilter, row.planted));

  return (
    <div className="space-y-3">
      <div className="mp-surface px-3.5 py-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 flex-1 min-w-0 basis-[260px] [&>.mp-segmented]:max-w-full [&>.mp-segmented]:flex-wrap">
          <HandbookSearch
            value={query}
            onChange={setQuery}
            placeholder={t('chrome.crop.searchPlaceholder')}
          />
          <HandbookChoice
            value={progressFilter}
            onChange={setProgressFilter}
            label={t('handbook.progress')}
            options={[
              { id: 'all', label: `${t('handbook.labels.all')} ${CROP_CATALOG.length}` },
              { id: 'missing', label: `${t('handbook.labels.missing')} ${countText(plantedCount === null ? null : rows.length - plantedCount)}` },
              { id: 'owned', label: `${t('handbook.labels.owned')} ${countText(plantedCount)}` },
            ]}
          />
        </div>
        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-1.5 sm:gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 sm:gap-2">
            <button
              type="button"
              onClick={() => togglePanel('forms')}
              aria-expanded={codexPanel === 'forms'}
              className={clsx('mp-btn mp-btn-sm max-sm:gap-1 max-sm:px-1.5', codexPanel === 'forms' && 'mp-btn-selected')}
              data-crop-forms-toggle
            >
              <Award className="hidden h-3.5 w-3.5 text-accent sm:block" />
              {t('cropWorkbench.formsToggle')}
              <DisclosureChevron expanded={codexPanel === 'forms'} />
            </button>
            <button
              type="button"
              onClick={() => togglePanel('levels')}
              aria-expanded={codexPanel === 'levels'}
              className={clsx('mp-btn mp-btn-sm max-sm:gap-1 max-sm:px-1.5', codexPanel === 'levels' && 'mp-btn-selected')}
              data-crop-levels-toggle
            >
              <Sprout className="hidden h-3.5 w-3.5 text-accent sm:block" />
              {t('cropWorkbench.levelsToggle', { lv: plantingLevel })}
              <DisclosureChevron expanded={codexPanel === 'levels'} />
            </button>
          </div>
          <HandbookLayoutToggle value={layout} onChange={setLayout} />
        </div>
      </div>

      <ProgressPanel progress={progress} />
      <CollectIconHint known={ownedFruits !== null} count={visibleCrops.length} kind="planted" spacing="stack">
        {ownedFruits && visibleCrops.length > 0 && <span aria-live="polite">{t('handbook.cropSummary', cropSummary(visibleCrops))}</span>}
      </CollectIconHint>

      {visibleCrops.length ? (
        layout === 'list' ? (
          <div className="@container w-full" data-crop-list-stage="true">
            <div className="hidden @[940px]:grid @[940px]:grid-cols-[262px_minmax(0,1fr)_120px_110px] @[1120px]:grid-cols-[292px_minmax(0,1fr)_136px_124px] @[1400px]:grid-cols-[332px_minmax(0,1fr)_150px_140px] items-center gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5 px-3.5 @[1120px]:px-4 @[1400px]:px-5 pt-0.5 pb-1.5 text-caption font-semibold text-text-muted">
              <span>{t('handbook.crops')}</span>
              <span>{t('cropWorkbench.listColCycle')}</span>
              <span className="text-right">{t('cropWorkbench.listColBasePrice')}</span>
              <span className="text-right">{t('cropWorkbench.listColKingPrice')}</span>
            </div>
            <div className="flex flex-col gap-3.5 @[940px]:gap-2 pt-2 pr-2 @[940px]:pt-0 @[940px]:pr-0">
              {visibleCrops.map(({ crop, fruitId, planted, name, cycleText, formsOwned }) => (
                <article
                  key={crop.seedId}
                  data-crop-list-row={crop.seedId}
                  className="relative min-w-0 mp-surface hover:border-border-strong transition-colors py-3.5 px-4 @[940px]:py-2.5 @[940px]:px-3.5 @[1120px]:px-4 @[1400px]:px-5 flex flex-col gap-3 @[940px]:grid @[940px]:grid-cols-[262px_minmax(0,1fr)_120px_110px] @[1120px]:grid-cols-[292px_minmax(0,1fr)_136px_124px] @[1400px]:grid-cols-[332px_minmax(0,1fr)_150px_140px] @[940px]:items-center @[940px]:gap-3 @[1120px]:gap-3.5 @[1400px]:gap-5"
                >
                  <div className="flex items-start gap-4 @[940px]:gap-3 min-w-0">
                    <CropIcon
                      fruitId={fruitId}
                      planted={planted}
                      label={`${t('handbook.markPlanted')} · ${name}`}
                      onToggle={onToggle}
                      className="w-[72px] h-[72px] rounded-panel p-1 @[940px]:w-[50px] @[940px]:h-[50px] @[1120px]:w-[54px] @[1120px]:h-[54px] @[1400px]:w-[58px] @[1400px]:h-[58px] @[940px]:rounded-md @[940px]:p-[3px] shrink-0 bg-bg-panel border border-border/70 inline-flex items-center justify-center overflow-hidden"
                    >
                      <HandbookItemIcon name={crop.name} size={64} className="!w-full !h-full" />
                    </CropIcon>
                    <div className="flex-1 min-w-0 pt-[1px] flex flex-col gap-[5px]">
                      <button
                        type="button"
                        onClick={() => onDetail(crop.seedId)}
                        className="text-heading @[940px]:text-heading font-bold @[940px]:leading-5 text-text-primary pr-3.5 @[940px]:pr-0 truncate text-left after:absolute after:inset-0 after:rounded-panel"
                      >
                        {name}
                      </button>
                      <CropBadges crop={crop} owned={formsOwned} />
                    </div>
                  </div>

                  <div className="hidden @[940px]:flex items-center flex-wrap gap-1.5 min-w-0">
                    <span className="inline-flex items-center h-6 px-2 rounded-xs border border-border bg-bg-canvas text-caption font-medium text-text-primary whitespace-nowrap">
                      {cycleText}
                    </span>
                  </div>

                  <div className="hidden @[940px]:block text-right text-body font-semibold text-text-primary tabular-nums whitespace-nowrap">
                    {t('handbook.coinsAmount', { price: crop.basePrice })}
                  </div>

                  <div className="hidden @[940px]:block text-right text-body font-medium text-text-secondary tabular-nums whitespace-nowrap">
                    {t('handbook.coinsAmount', { price: crop.kingPrice })}
                  </div>

                  <div
                    data-crop-l2-footer={crop.seedId}
                    className="mt-auto pt-1.5 flex @[940px]:hidden items-center justify-between gap-2 text-caption leading-4 text-text-muted tabular-nums"
                  >
                    <span className="truncate">{cycleText}</span>
                    <span className="inline-flex items-baseline gap-2 shrink-0 whitespace-nowrap">
                      <span className="inline-flex items-baseline gap-1">
                        <span>{t('cropWorkbench.listColBasePrice')}</span>
                        <strong className="text-body font-semibold text-text-primary">{crop.basePrice}</strong>
                      </span>
                      <span className="inline-flex items-baseline gap-1">
                        <span>{t('cropWorkbench.listColKingPrice')}</span>
                        <strong className="text-body font-semibold text-text-primary">{crop.kingPrice}</strong>
                      </span>
                    </span>
                  </div>
                </article>
              ))}
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,285px),1fr))] gap-4 pr-2 items-stretch" data-crop-grid="true">
            {visibleCrops.map(({ crop, fruitId, planted, name, cycleText, formsOwned }) => (
              <article
                key={crop.seedId}
                data-crop-card={crop.seedId}
                className="relative @container min-w-0 mp-surface py-3.5 px-[clamp(14px,5cqi,18px)] hover:border-border-strong transition-colors flex flex-col gap-3"
              >
                <div className="flex items-start gap-[clamp(16px,5.5cqi,20px)] min-w-0">
                  <CropIcon
                    fruitId={fruitId}
                    planted={planted}
                    label={`${t('handbook.markPlanted')} · ${name}`}
                    onToggle={onToggle}
                    className="w-[72px] h-[72px] rounded-panel p-1 bg-bg-panel border border-border/70 shrink-0 inline-flex items-center justify-center overflow-hidden"
                  >
                    <HandbookItemIcon name={crop.name} size={64} />
                  </CropIcon>
                  <div className="flex-1 min-w-0 min-h-[72px] pt-[1px] flex flex-col gap-[5px]">
                    <button
                      type="button"
                      onClick={() => onDetail(crop.seedId)}
                      className="text-heading font-bold text-text-primary pr-3.5 truncate text-left after:absolute after:inset-0 after:rounded-panel"
                    >
                      {name}
                    </button>
                    <CropBadges crop={crop} owned={formsOwned} />
                    <span className="text-caption text-text-secondary">{cycleText}</span>
                  </div>
                </div>

                <div className="mt-auto pt-1.5 flex items-center justify-between gap-2 text-caption leading-4 text-text-muted tabular-nums whitespace-nowrap">
                  <span className="inline-flex items-baseline gap-1">
                    <span>{t('cropWorkbench.listColBasePrice')}</span>
                    <strong className="text-body font-semibold text-text-primary">
                      {t('handbook.coinsAmount', { price: crop.basePrice })}
                    </strong>
                  </span>
                  <span className="inline-flex items-baseline gap-1">
                    <span>{t('cropWorkbench.listColKingPrice')}</span>
                    <strong className="text-body font-semibold text-text-primary">{crop.kingPrice}</strong>
                  </span>
                </div>
              </article>
            ))}
          </div>
        )
      ) : (
        <p className="text-sm text-text-secondary">{t('handbook.noResults')}</p>
      )}
    </div>
  );
}
