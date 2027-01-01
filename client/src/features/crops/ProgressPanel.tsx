import { Check } from 'lucide-react';
import clsx from 'clsx';
import { CROP_CATALOG, PLANTING_LEVELS } from '@/catalog/cropPlanting';
import { localizedItemName } from '@/catalog/gameNames';
import { countMarked, isMarked } from '@/records/marks';
import { countText } from '@/utils/uiText';
import { HandbookProgress, ProgressGrid } from '@/components/items/HandbookProgress';
import { ProgressBatchButton } from '@/components/items/ProgressBatch';
import { handbookSelected } from '@/components/ui/HandbookUI';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { useCropLabels } from './useCropLabels';
import type { useCropProgress } from './useCropProgress';

const radiantIds = CROP_CATALOG.flatMap(crop => crop.mutants.map(m => m.fruitId));

type CropProgressProps = { progress: ReturnType<typeof useCropProgress> };

/** 页头入口始终统计全部果实形态，和下方作物列表的筛选无关。 */
export function CropCollectionProgress({ progress }: CropProgressProps) {
  const { t, cropName } = useCropLabels();
  const { ownedFruits, fruitIds, batch } = progress;

  return (
    <HandbookProgress label={t('handbook.fruitIndexPill')} marked={ownedFruits} total={fruitIds.length} batch={batch} ids={fruitIds}>
      {(marked) => (
        <>
          <ProgressGrid marked={marked} batch={batch} rows={CROP_CATALOG.map((crop) => ({
            id: String(crop.seedId),
            label: cropName(crop),
            icon: crop.name,
            ids: crop.fruits.map((fruit) => fruit.id),
          }))} />
          <p className="border-t border-border pt-3 text-xs tabular-nums text-text-secondary">
            {t('cropWorkbench.codexSub', { radiantOwned: countMarked(marked, radiantIds), radiantTotal: radiantIds.length })}
          </p>
        </>
      )}
    </HandbookProgress>
  );
}

export function ProgressPanel({ progress }: CropProgressProps) {
  const { t, lang, cropName } = useCropLabels();
  const { ownedFruits, plantingLevel, setLevel, toggleOwnedFruit, codexPanel, batch } = progress;
  if (!codexPanel) return null;

  return (
    <>
      {codexPanel === 'levels' && (
        <div className="mp-surface space-y-2 px-3.5 py-2.5" data-crop-levels>
          <p className="text-xs text-text-secondary">{t('cropWorkbench.currentLevelHint', { lv: plantingLevel })}</p>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,260px),1fr))] gap-3">
            {PLANTING_LEVELS.map((lv) => {
              const reached = plantingLevel >= lv.level;
              const isCurrent = plantingLevel === lv.level;
              return (
                <button
                  key={lv.level}
                  aria-pressed={isCurrent}
                  type="button"
                  onClick={() => setLevel(lv.level)}
                  className={clsx(
                    'rounded-xl border p-3 text-left transition-all space-y-1.5',
                    isCurrent
                      ? handbookSelected
                      : reached
                        ? 'border-success/35 bg-success/8'
                        : 'border-border bg-bg-secondary/65 hover:border-accent/40',
                  )}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold text-text-primary">
                      Lv.{lv.level}
                    </span>
                    <span className="text-caption font-mono text-text-secondary">
                      {t('cropWorkbench.maxBagsCap', { bags: lv.maxFertilizerBags })}
                    </span>
                  </div>
                  <p className="text-caption text-text-primary font-medium">
                    {t('cropWorkbench.reqPrefix')}: {t(`cropWorkbench.levelRequirements.${lv.level}`)}
                  </p>
                  <p className="text-caption text-text-secondary leading-relaxed">
                    {t(`cropWorkbench.levelUnlocks.${lv.level}`)}
                  </p>
                </button>
              );
            })}
          </div>
        </div>
      )}
      {codexPanel === 'forms' && (
        <div className="space-y-3" data-crop-forms>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,320px),1fr))] gap-4">
            {CROP_CATALOG.map((crop) => {
              const ids = crop.fruits.map((f) => f.id);
              const cnt = countMarked(ownedFruits, ids);
              const name = cropName(crop);
              return (
                <div
                  key={crop.seedId}
                  className="mp-surface py-3.5 px-4 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <HandbookItemIcon name={crop.name} size={28} />
                      <span className="text-sm font-bold text-text-primary">{name}</span>
                      <span className="rounded-full bg-bg-tertiary px-2 py-0.5 text-xs font-mono text-text-secondary">
                        {countText(cnt)}/{crop.fruits.length}
                      </span>
                    </div>
                    <ProgressBatchButton batch={batch} ids={ids} label={name} selectLabel={t('cropWorkbench.selectAllCrop')} />
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {crop.fruits.map((f, idx) => {
                      const checked = isMarked(ownedFruits, f.id);
                      const isRadiant = idx >= 5;
                      return (
                        <button
                          key={f.id}
                          aria-pressed={checked ?? undefined}
                          disabled={checked === null}
                          type="button"
                          onClick={() => toggleOwnedFruit(f.id)}
                          className={clsx(
                            'inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-all',
                            checked
                              ? 'border-success/55 bg-success/12 text-text-primary font-semibold'
                              : isRadiant
                                ? 'border-accent/35 bg-accent/5 text-text-primary hover:border-accent/60'
                                : 'border-border bg-bg-secondary text-text-secondary hover:text-text-primary',
                          )}
                        >
                          {checked && <Check className="h-3 w-3" />}
                          <HandbookItemIcon name={f.name} size={23} />
                          <span>{localizedItemName(f.name, undefined, lang)}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
