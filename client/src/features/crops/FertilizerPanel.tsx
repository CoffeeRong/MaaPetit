import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from 'react';
import clsx from 'clsx';
import { AlertTriangle, Info, Minus, Plus, Trash2, Wand2 } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { Segmented } from '@/components/ui/Segmented';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { PLANTING_LEVELS } from '@/catalog/cropPlanting';
import { DeadlinePlanner } from './DeadlinePlanner';
import { deadlineAt, isDeadlineTier } from './fertilizerDeadline';
import { FertilizerWizard } from './FertilizerWizard';
import {
  FERTILIZER_MATERIALS, FERTILIZER_TYPES, MAX_FERTILIZER_INPUT_ITEMS, NPK_NEEDED, evaluateFertilizerBlend,
  getFertilizerTiersForLevel, recommendFertilizerCombos, type FertilizerBlendEvaluation, type FertilizerId,
  type FertilizerInputItem, type MaterialRank, type RecommendedFertilizerCombo,
} from '@/catalog/fertilizer';
import { formatDuration } from './duration';
import { FertilizerTimerCard } from './FertilizerTimerCard';
import { useFertilizerLabels } from './fertilizerLabels';

interface FertilizerPanelProps {
  inputs: ReturnType<typeof useFertilizerInputs>;
  plantingLevel: number;
  onLevelChange: (level: number) => void;
  onClose: () => void;
  onOpenAssist?: () => void;
}

export function useFertilizerInputs() {
  const [targetFertilizer, setTargetFertilizer] = useState<FertilizerId>('SUPERIOR');
  const [targetBags, setTargetBags] = useState<number>(20);
  const [blendInputs, setBlendInputs] = useState<FertilizerInputItem[]>(() => [
    { materialId: 'withered', rank: 0, count: 2 },
    { materialId: 'crop_fruit', rank: 0, count: 14 },
  ]);
  return { targetFertilizer, setTargetFertilizer, targetBags, setTargetBags, blendInputs, setBlendInputs };
}

function useNow(intervalMs = 30000) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function FertilizerPanel({ inputs, plantingLevel, onLevelChange, onClose, onOpenAssist }: FertilizerPanelProps) {
  const { t, fertName } = useFertilizerLabels();
  const { targetFertilizer, setTargetFertilizer, targetBags, setTargetBags, blendInputs, setBlendInputs } = inputs;
  const now = useNow();
  const [view, setView] = useState<'full' | 'wizard'>('full');
  const [deadline, setDeadline] = useState(() => deadlineAt(now, '23:30'));

  const fertilizerTiers = useMemo(
    () => getFertilizerTiersForLevel(plantingLevel),
    [plantingLevel],
  );
  const effectiveTargetBags = useMemo(() => {
    const maxBags = fertilizerTiers[fertilizerTiers.length - 1]?.bags ?? 15;
    return Math.min(targetBags, maxBags);
  }, [fertilizerTiers, targetBags]);

  const blendEval = useMemo(
    () => evaluateFertilizerBlend(plantingLevel, blendInputs),
    [plantingLevel, blendInputs],
  );
  const recommendedCombos = useMemo(
    () => recommendFertilizerCombos(plantingLevel, targetFertilizer, effectiveTargetBags),
    [plantingLevel, targetFertilizer, effectiveTargetBags],
  );

  return (
    <div className="@container space-y-4">
      <FertilizerTimerCard onClose={onClose} onOpenAssist={onOpenAssist} />
      <div className="flex justify-end">
        <Segmented<'full' | 'wizard'>
          ariaLabel={t('cropWorkbench.viewWizard')}
          semantic="toggle"
          size="sm"
          options={[
            { value: 'full', label: t('cropWorkbench.viewFull') },
            { value: 'wizard', label: t('cropWorkbench.viewWizard') },
          ]}
          value={view}
          onChange={setView}
        />
      </div>
      {view === 'wizard' ? (
        <FertilizerWizard
          plantingLevel={plantingLevel}
          onLevelChange={onLevelChange}
          targetFertilizer={targetFertilizer}
          onTargetFertilizerChange={setTargetFertilizer}
          now={now}
          deadline={deadline}
          onDeadlineChange={setDeadline}
          onExit={() => setView('full')}
          onApply={(items, bags) => {
            setTargetBags(bags);
            setBlendInputs(items);
            setView('full');
          }}
        />
      ) : (
        <>
          <div className="mp-surface flex flex-wrap items-center justify-between gap-3 p-4 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-text-primary">
                {t('cropWorkbench.plantingLevelLabel')}
              </span>
              <SelectDropdown
                ariaLabel={t('cropWorkbench.plantingLevelLabel')}
                value={String(plantingLevel)}
                onChange={(val) => onLevelChange(Number(val))}
                align="start"
                minMenuWidth={180}
                className="min-w-[152px]"
                triggerClassName="!h-8 !rounded-lg !border-border !bg-bg-secondary !px-2.5 !text-xs !font-semibold !text-text-primary"
                options={PLANTING_LEVELS.map((lv) => ({
                  value: String(lv.level),
                  label: `Lv.${lv.level} (${t('cropWorkbench.maxBagsCap', { bags: lv.maxFertilizerBags })})`,
                }))}
              />
            </div>
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <span className="font-semibold text-text-primary">{t('cropWorkbench.targetFertLabel')}</span>
              <Segmented<FertilizerId>
                ariaLabel={t('cropWorkbench.targetFertLabel')}
                semantic="toggle"
                size="sm"
                className="max-w-full flex-wrap"
                options={FERTILIZER_TYPES.map(ft => ({ value: ft.id, label: fertName(ft) }))}
                value={targetFertilizer}
                onChange={setTargetFertilizer}
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-text-secondary">
                {t('cropWorkbench.targetTierLabel')}
              </span>
              <SelectDropdown
                ariaLabel={t('cropWorkbench.targetTierLabel')}
                value={String(effectiveTargetBags)}
                onChange={(val) => setTargetBags(Number(val))}
                align="end"
                minMenuWidth={210}
                className="min-w-[180px]"
                triggerClassName="!h-8 !rounded-lg !border-border !bg-bg-secondary !px-2.5 !text-xs !font-semibold !text-text-primary tabular-nums"
                options={fertilizerTiers
                  .filter(isDeadlineTier)
                  .map((tr) => ({
                    value: String(tr.bags),
                    label: t('cropWorkbench.tierOption', {
                      bags: tr.bags,
                      score: tr.scoreBar,
                      time: formatDuration(tr.minutes, t),
                    }),
                  }))}
              />
            </div>
          </div>
          <DeadlinePlanner
            plantingLevel={plantingLevel}
            now={now}
            deadline={deadline}
            onDeadlineChange={setDeadline}
            currentBags={effectiveTargetBags}
            onPickBags={setTargetBags}
          />
          <div className="grid grid-cols-1 gap-4 @[920px]:grid-cols-12">
            <div className="min-w-0 space-y-4 @[920px]:col-span-7">
              <BlendSummary blendEval={blendEval} />
              <MaterialList blendInputs={blendInputs} setBlendInputs={setBlendInputs} blendEval={blendEval} />
            </div>
            <div className="min-w-0 space-y-4 @[920px]:col-span-5">
              <ComboList
                recommendedCombos={recommendedCombos}
                effectiveTargetBags={effectiveTargetBags}
                onApply={setBlendInputs}
              />
              <FertilizerReference />
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function BlendSummary({ blendEval }: { blendEval: FertilizerBlendEvaluation }) {
  const { t, fertName } = useFertilizerLabels();
  return (
    <div className="mp-surface p-4 space-y-4">
      <div className="grid grid-cols-2 gap-3 @[500px]:grid-cols-4">
        <div className="px-3 py-2.5">
          <p className="text-caption text-text-secondary">
            {t('cropWorkbench.outputBagsLabel')}
          </p>
          <p className="mt-0.5 text-xl font-bold text-text-primary tabular-nums">
            {t('cropWorkbench.bagsCount', { count: blendEval.outputBags })}
          </p>
        </div>
        <div className="px-3 py-2.5">
          <p className="text-caption text-text-secondary">
            {t('cropWorkbench.fermentTimeLabel')}
          </p>
          <p className="mt-0.5 text-base font-bold text-text-primary tabular-nums">
            {formatDuration(blendEval.fermentMinutes, t)}
          </p>
        </div>
        <div className="px-3 py-2.5">
          <p className="text-caption text-text-secondary">
            {t('cropWorkbench.totalScoreLabel')}
          </p>
          <p className="mt-0.5 text-xl font-bold text-text-primary tabular-nums">
            {blendEval.totalScore}
          </p>
        </div>
        <div className="px-3 py-2.5">
          <p className="text-caption text-text-secondary">
            {t('cropWorkbench.overflowLabel')}
          </p>
          <p
            className={clsx(
              'mt-0.5 w-fit rounded px-1 text-xl font-bold tabular-nums text-text-primary',
              blendEval.overflowScore > 0 ? 'bg-warning/15' : 'bg-success/15',
            )}
          >
            {blendEval.overflowScore}
          </p>
        </div>
      </div>

      {/* N / P / K 进度条 */}
      <div className="grid grid-cols-1 gap-2.5 @[450px]:grid-cols-3">
        {[
          {
            key: 'N',
            label: t('cropWorkbench.npkN'),
            value: blendEval.totalN,
            threshold: NPK_NEEDED.N,
            hit: blendEval.totalN >= NPK_NEEDED.N,
          },
          {
            key: 'P',
            label: t('cropWorkbench.npkP'),
            value: blendEval.totalP,
            threshold: NPK_NEEDED.P,
            hit: blendEval.totalP >= NPK_NEEDED.P,
          },
          {
            key: 'K',
            label: t('cropWorkbench.npkK'),
            value: blendEval.totalK,
            threshold: NPK_NEEDED.K,
            hit: blendEval.totalK >= NPK_NEEDED.K,
          },
        ].map((bar) => (
          <div
            key={bar.key}
            className={clsx(
              'rounded-xl border px-3 py-2 space-y-1',
              bar.hit
                ? 'border-success/45 bg-success/10'
                : 'border-border bg-bg-secondary/70',
            )}
          >
            <div className="flex flex-wrap items-center justify-between gap-x-1 text-xs tabular-nums">
              <span className="font-semibold text-text-primary">{bar.label}</span>
              <span
                className={clsx(
                  'font-mono font-bold',
                  bar.hit ? 'text-text-primary' : 'text-text-secondary',
                )}
              >
                {bar.value} / {bar.threshold}
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-bg-tertiary">
              <div
                className={clsx(
                  'h-full rounded-full transition-all',
                  bar.hit ? 'bg-success' : 'bg-accent/70',
                )}
                style={{
                  width: `${Math.min(100, (bar.value / bar.threshold) * 100)}%`,
                }}
              />
            </div>
          </div>
        ))}
      </div>

      {/* 3 种肥料概率分布 */}
      <div className="space-y-2">
        {FERTILIZER_TYPES.map((ft) => {
          const pct = blendEval.probabilities[ft.id] * 100;
          const boosted = blendEval.triggeredBonus === ft.id;
          return (
            <div key={ft.id} className="flex items-center gap-2.5 text-xs">
              <span className="w-36 max-w-[42%] shrink-0 font-semibold text-text-primary truncate">
                {fertName(ft)}
              </span>
              <div className="h-3.5 flex-1 overflow-hidden rounded-md bg-bg-tertiary">
                <div
                  className={clsx(
                    'h-full rounded-md transition-all',
                    boosted ? 'bg-success' : 'bg-accent',
                  )}
                  style={{ width: `${pct}%` }}
                />
              </div>
              <span className="w-16 shrink-0 text-right font-mono font-bold tabular-nums text-text-primary">
                {pct.toFixed(1)}%
              </span>
              {boosted && (
                <span className="shrink-0 rounded bg-success/15 px-1.5 py-0.5 text-micro font-bold text-text-primary">
                  +20%
                </span>
              )}
            </div>
          );
        })}
      </div>

      {blendEval.exceedsItemLimit && (
        <div className="flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-text-primary">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
          <span>
            {t('cropWorkbench.inputLimitExceeded', {
              count: blendEval.totalItems,
              max: MAX_FERTILIZER_INPUT_ITEMS,
            })}
          </span>
        </div>
      )}

      {blendEval.nextTier && blendEval.overflowScore > 0 && (
        <div className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/10 px-3 py-2 text-xs text-text-primary">
          <Info className="h-4 w-4 shrink-0 text-accent" />
          <span>
            {t('cropWorkbench.overflowTip', {
              overflow: blendEval.overflowScore,
              need: blendEval.pointsToNextTier,
              nextBags: blendEval.nextTier.bags,
            })}
          </span>
        </div>
      )}
    </div>
  );
}

function MaterialList({ blendInputs, setBlendInputs, blendEval }: {
  blendInputs: FertilizerInputItem[];
  setBlendInputs: Dispatch<SetStateAction<FertilizerInputItem[]>>;
  blendEval: FertilizerBlendEvaluation;
}) {
  const { t, matName, matExamples, rankLabels } = useFertilizerLabels();
  const updateBlendMaterial = (materialId: string, rank: MaterialRank, delta: number) => {
    setBlendInputs((prev) => {
      const currentTotal = prev.reduce((sum, it) => sum + Math.max(0, it.count), 0);
      const allowedDelta =
        delta > 0 ? Math.min(delta, Math.max(0, MAX_FERTILIZER_INPUT_ITEMS - currentTotal)) : delta;
      if (allowedDelta === 0) return prev;
      const idx = prev.findIndex((it) => it.materialId === materialId && it.rank === rank);
      if (idx === -1) {
        if (allowedDelta <= 0) return prev;
        return [...prev, { materialId, rank, count: allowedDelta }];
      }
      const nextCount = Math.max(0, prev[idx].count + allowedDelta);
      if (nextCount === 0) {
        return prev.filter((_, i) => i !== idx);
      }
      const copy = [...prev];
      copy[idx] = { ...copy[idx], count: nextCount };
      return copy;
    });
  };

  return (
    <div className="mp-surface p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-text-primary">
          {t('cropWorkbench.customInputTitle')}
        </h3>
        <div className="flex items-center gap-2">
          <span
            className={clsx(
              'rounded-lg border px-2 py-1 text-xs font-mono font-semibold tabular-nums',
              blendEval.exceedsItemLimit
                ? 'border-danger/45 bg-danger/10 text-danger'
                : blendEval.totalItems >= MAX_FERTILIZER_INPUT_ITEMS
                  ? 'border-warning/45 bg-warning/15 text-text-primary'
                  : 'border-border bg-bg-secondary text-text-secondary',
            )}
          >
            {t('cropWorkbench.inputCountBadge', {
              count: blendEval.totalItems,
              max: MAX_FERTILIZER_INPUT_ITEMS,
            })}
          </span>
          <Button size="sm" icon={<Trash2 className="size-3.5" />} onClick={() => setBlendInputs([])}>
            {t('cropWorkbench.clearAll')}
          </Button>
        </div>
      </div>

      <div className="space-y-2">
        {FERTILIZER_MATERIALS.map((mat) => {
          const rank0 =
            blendInputs.find((i) => i.materialId === mat.id && i.rank === 0)?.count ??
            0;
          const rank1 =
            blendInputs.find((i) => i.materialId === mat.id && i.rank === 1)?.count ??
            0;
          const hasAny = rank0 + rank1 > 0;
          return (
            <div
              key={mat.id}
              className={clsx(
                'rounded-xl border px-3 py-2.5 flex flex-wrap items-center justify-between gap-2',
                hasAny
                  ? 'border-accent/45 bg-accent/8'
                  : 'border-border/75 bg-bg-secondary/60',
              )}
            >
              <div className="min-w-0 flex-auto basis-44">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-semibold text-text-primary">
                    {matName(mat)}
                  </span>
                  <span className="text-caption font-mono text-text-secondary">
                    N:{mat.nByRank[0]} P:{mat.pByRank[0]} K:{mat.kByRank[0]} ·{' '}
                    {t('cropWorkbench.scoreShort', { val: mat.scoreByRank[0] })}
                  </span>
                </div>
                <p className="text-caption text-text-secondary truncate">
                  {matExamples(mat)}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {([0, 1] as const).map((rk) => {
                  const cnt = rk === 0 ? rank0 : rank1;
                  return (
                    <div
                      key={rk}
                      className="inline-flex items-center gap-1 rounded-lg border border-border bg-bg-primary px-1.5 py-1 text-xs"
                    >
                      <span className="text-micro text-text-secondary">
                        {rankLabels[rk]}
                      </span>
                      <button
                        type="button"
                        disabled={cnt === 0}
                        aria-label={t('cropWorkbench.decreaseCount', { name: `${matName(mat)} ${rankLabels[rk]}` })}
                        onClick={() => updateBlendMaterial(mat.id, rk, -1)}
                        className="rounded p-0.5 text-text-secondary hover:bg-bg-hover disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <Minus className="h-3 w-3" />
                      </button>
                      <span className="w-5 text-center font-mono font-bold tabular-nums">
                        {cnt}
                      </span>
                      <button
                        type="button"
                        disabled={blendEval.totalItems >= MAX_FERTILIZER_INPUT_ITEMS}
                        data-mp-tooltip=""
                        aria-label={
                          blendEval.totalItems >= MAX_FERTILIZER_INPUT_ITEMS
                            ? t('cropWorkbench.inputLimitReached', {
                                max: MAX_FERTILIZER_INPUT_ITEMS,
                              })
                            : t('cropWorkbench.increaseCount', { name: `${matName(mat)} ${rankLabels[rk]}` })
                        }
                        onClick={() => updateBlendMaterial(mat.id, rk, 1)}
                        className="rounded p-0.5 text-text-secondary hover:bg-bg-hover disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-transparent"
                      >
                        <Plus className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ComboList({ recommendedCombos, effectiveTargetBags, onApply }: {
  recommendedCombos: RecommendedFertilizerCombo[];
  effectiveTargetBags: number;
  onApply: (items: FertilizerInputItem[]) => void;
}) {
  const { t, matName, rankLabels } = useFertilizerLabels();
  return (
    <div className="mp-surface p-4 space-y-3">
      <div className="flex items-center gap-2">
        <Wand2 className="h-4 w-4 text-accent" />
        <h3 className="text-sm font-semibold text-text-primary">
          {t('cropWorkbench.recommendedCombosTitle', { bags: effectiveTargetBags })}
        </h3>
      </div>
      <p className="text-xs leading-relaxed text-text-secondary">
        {t('cropWorkbench.recommendationSafetyNote')}
      </p>

      <div className="space-y-2.5">
        {recommendedCombos.map((combo) => (
          <div
            key={combo.id}
            className="space-y-2 border-t border-border/70 pt-3"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <h4 className="text-sm font-bold text-text-primary">
                  {t(`chrome.crop.combo.${combo.titleKey}`)}
                </h4>
                <p className="mt-0.5 text-xs text-text-secondary leading-relaxed">
                  {t(`chrome.crop.combo.${combo.noteKey}`)}
                </p>
              </div>
              <Button size="sm" variant="secondary" className="shrink-0" onClick={() => onApply(combo.items)}>
                {t('cropWorkbench.applyCombo')}
              </Button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {combo.items.map((it, i) => {
                const mat = FERTILIZER_MATERIALS.find((m) => m.id === it.materialId);
                return (
                  <span
                    key={i}
                    className="rounded-lg border border-border bg-bg-primary px-2 py-0.5 text-xs font-medium text-text-primary"
                  >
                    {mat ? matName(mat) : it.materialId} (
                    {rankLabels[it.rank]}) ×{it.count}
                  </span>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-2 text-caption font-mono text-text-secondary tabular-nums">
              <span>
                N:{combo.evalResult.totalN} P:{combo.evalResult.totalP} K:
                {combo.evalResult.totalK}
              </span>
              <span>·</span>
              <span>
                {t('cropWorkbench.comboItemsCount', {
                  count: combo.evalResult.totalItems,
                  max: MAX_FERTILIZER_INPUT_ITEMS,
                })}
              </span>
              <span>·</span>
              <span className="text-text-primary font-semibold">
                {t('cropWorkbench.bagsCount', { count: combo.evalResult.outputBags })}
              </span>
              <span>·</span>
              <span
                className={clsx('rounded px-1 text-text-primary',
                  combo.evalResult.outputBags === effectiveTargetBags && combo.evalResult.overflowScore === 0
                    ? 'bg-success/15 font-semibold'
                    : 'bg-warning/15',
                )}
              >
                {combo.evalResult.outputBags === effectiveTargetBags && combo.evalResult.overflowScore === 0
                  ? t('cropWorkbench.exactFertilizerTier')
                  : t('cropWorkbench.overflowShort', { val: combo.evalResult.overflowScore })}
              </span>
              {combo.evalResult.outputBags !== effectiveTargetBags && (
                <span className="text-warning">
                  {t('cropWorkbench.fertilizerTierDiffers', { count: effectiveTargetBags })}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function FertilizerReference() {
  const { t, fertName, fertCond, fertEffect, fertPitfall } = useFertilizerLabels();
  return (
    <div className="mp-surface p-4 space-y-2.5">
      <h3 className="text-sm font-semibold text-text-primary">
        {t('cropWorkbench.fertPitfallsTitle')}
      </h3>
      {FERTILIZER_TYPES.map((ft) => (
        <div
          key={ft.id}
          className="space-y-1 border-t border-border/70 pt-3 text-xs"
        >
          <div className="font-bold text-text-primary">
            {fertName(ft)}
          </div>
          <p className="text-text-secondary">
            {fertCond(ft)}
          </p>
          <p className="text-text-primary">{fertEffect(ft)}</p>
          <p className="text-text-primary flex items-start gap-1">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <span>{fertPitfall(ft)}</span>
          </p>
        </div>
      ))}
    </div>
  );
}
