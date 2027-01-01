import { useMemo, useState } from 'react';
import clsx from 'clsx';
import { AlertTriangle, ArrowLeft, ArrowRight, Check } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import { PLANTING_LEVELS } from '@/catalog/cropPlanting';
import {
  evaluateFertilizerDeadline, FERTILIZER_MATERIALS, FERTILIZER_TYPES, getFertilizerTiersForLevel, getFertilizerTiersWithDeadline,
  MAX_FERTILIZER_INPUT_ITEMS, pickTierForDeadline, recommendFertilizerCombos, type FertilizerId, type FertilizerInputItem,
} from '@/catalog/fertilizer';
import { formatDuration } from './duration';
import { DeadlinePlanner } from './DeadlinePlanner';
import { formatDeadlineFinish, isDeadlineTier } from './fertilizerDeadline';
import { useFertilizerLabels } from './fertilizerLabels';

export function FertilizerWizard({ plantingLevel, onLevelChange, targetFertilizer, onTargetFertilizerChange, now, deadline, onDeadlineChange, onApply, onExit }: {
  plantingLevel: number;
  onLevelChange: (level: number) => void;
  targetFertilizer: FertilizerId;
  onTargetFertilizerChange: (id: FertilizerId) => void;
  now: Date;
  deadline: Date;
  onDeadlineChange: (value: Date) => void;
  onApply: (items: FertilizerInputItem[], bags: number) => void;
  onExit: () => void;
}) {
  const { t, fertName, fertCond, matName, rankLabels } = useFertilizerLabels();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [wizardBags, setWizardBags] = useState<number | null>(null);
  const [selectedComboId, setSelectedComboId] = useState<string | null>(null);

  const tiers = useMemo(
    () => getFertilizerTiersWithDeadline(plantingLevel, now, deadline).filter(isDeadlineTier),
    [plantingLevel, now, deadline],
  );
  const recommendedTier = pickTierForDeadline(tiers);
  const selectedTier = tiers.find((tier) => tier.bags === wizardBags);
  const effectiveBags = selectedTier?.bags ?? recommendedTier?.bags ?? null;
  const combos = useMemo(
    () => (effectiveBags === null ? [] : recommendFertilizerCombos(plantingLevel, targetFertilizer, effectiveBags)),
    [plantingLevel, targetFertilizer, effectiveBags],
  );
  const selectedCombo = combos.find((combo) => combo.id === selectedComboId) ?? null;
  const selectedDeadline = selectedCombo
    ? evaluateFertilizerDeadline(now, deadline, selectedCombo.evalResult.fermentMinutes)
    : null;

  const goStep2 = () => {
    setSelectedComboId(null);
    setStep(2);
  };
  const goStep3 = () => {
    setWizardBags(effectiveBags);
    setSelectedComboId(null);
    setStep(3);
  };

  return (
    <div className="mp-surface space-y-4 p-4" data-fertilizer-wizard>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold text-text-secondary">
          {t('cropWorkbench.wizardStepProgress', { current: step })}
        </span>
        <Button size="sm" variant="quiet" onClick={onExit}>
          {t('cropWorkbench.wizardExit')}
        </Button>
      </div>

      {step === 1 && (
        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-text-primary">{t('cropWorkbench.wizardStep1Title')}</h3>
            <p className="mt-0.5 text-xs text-text-secondary">{t('cropWorkbench.wizardStep1Hint')}</p>
          </div>
          <div className="grid grid-cols-1 gap-2 @[620px]:grid-cols-3">
            {FERTILIZER_TYPES.map((ft) => (
              <button
                key={ft.id}
                type="button"
                onClick={() => onTargetFertilizerChange(ft.id)}
                aria-pressed={targetFertilizer === ft.id}
                className={clsx(
                  'rounded-xl border p-3 text-left transition-colors',
                  targetFertilizer === ft.id
                    ? 'border-accent bg-accent/15'
                    : 'border-border bg-bg-secondary hover:border-accent/60',
                )}
              >
                <span className="flex items-center gap-2 text-sm font-bold text-text-primary">
                  {targetFertilizer === ft.id && <Check className="h-4 w-4 text-accent" />}
                  {fertName(ft)}
                </span>
                <span className="mt-1 block text-xs leading-relaxed text-text-secondary">{fertCond(ft)}</span>
              </button>
            ))}
          </div>
          <div className="flex justify-end">
            <Button onClick={goStep2} icon={<ArrowRight className="size-3.5" />}>
              {t('cropWorkbench.wizardNext')}
            </Button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-text-primary">{t('cropWorkbench.wizardStep2Title')}</h3>
            <p className="mt-0.5 text-xs text-text-secondary">{t('cropWorkbench.wizardStep2Hint')}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-text-primary">{t('cropWorkbench.plantingLevelLabel')}</span>
            <SelectDropdown
              ariaLabel={t('cropWorkbench.plantingLevelLabel')}
              value={String(plantingLevel)}
              onChange={(val) => {
                const level = Number(val);
                if (!getFertilizerTiersForLevel(level).some((tier) => tier.bags === wizardBags)) {
                  setWizardBags(null);
                }
                onLevelChange(level);
              }}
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
          <DeadlinePlanner
            plantingLevel={plantingLevel}
            now={now}
            deadline={deadline}
            onDeadlineChange={onDeadlineChange}
            currentBags={effectiveBags ?? -1}
            onPickBags={setWizardBags}
          />
          {effectiveBags === null && (
            <div className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/10 px-3 py-2 text-xs text-text-primary">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
              <span>{t('cropWorkbench.wizardNoTier')}</span>
            </div>
          )}
          <div className="flex justify-between">
            <Button variant="secondary" onClick={() => setStep(1)} icon={<ArrowLeft className="size-3.5" />}>
              {t('cropWorkbench.wizardPrev')}
            </Button>
            <Button onClick={goStep3} disabled={effectiveBags === null} icon={<ArrowRight className="size-3.5" />}>
              {t('cropWorkbench.wizardNext')}
            </Button>
          </div>
        </div>
      )}

      {step === 3 && (
        <div className="space-y-3">
          <div>
            <h3 className="text-sm font-semibold text-text-primary">{t('cropWorkbench.wizardStep3Title')}</h3>
            <p className="mt-0.5 text-xs leading-relaxed text-text-secondary">{t('cropWorkbench.wizardStep3Hint')}</p>
          </div>
          {selectedCombo && selectedDeadline ? (
            <div className="space-y-3 rounded-xl border border-accent/45 bg-accent/8 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <Check className="h-4 w-4 text-accent" />
                <h4 className="text-sm font-bold text-text-primary">{t('cropWorkbench.wizardFinalTitle')}</h4>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {selectedCombo.items.map((it, i) => {
                  const mat = FERTILIZER_MATERIALS.find((m) => m.id === it.materialId);
                  return (
                    <span key={i} className="rounded-lg border border-border bg-bg-primary px-2 py-0.5 text-xs font-medium text-text-primary">
                      {mat ? matName(mat) : it.materialId} ({rankLabels[it.rank]}) ×{it.count}
                    </span>
                  );
                })}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs text-text-secondary tabular-nums">
                <span>
                  N:{selectedCombo.evalResult.totalN} P:{selectedCombo.evalResult.totalP} K:
                  {selectedCombo.evalResult.totalK}
                </span>
                <span>·</span>
                <span>
                  {t('cropWorkbench.comboItemsCount', {
                    count: selectedCombo.evalResult.totalItems,
                    max: MAX_FERTILIZER_INPUT_ITEMS,
                  })}
                </span>
                <span>·</span>
                <span className="font-semibold text-text-primary">
                  {t('cropWorkbench.wizardFinalSummary', {
                    bags: selectedCombo.evalResult.outputBags,
                    time: formatDuration(selectedCombo.evalResult.fermentMinutes, t),
                    finish: formatDeadlineFinish(selectedDeadline, t),
                  })}
                </span>
                <span
                  className={clsx(
                    'rounded px-1 font-semibold text-text-primary',
                    selectedDeadline.fits ? 'bg-success/15' : 'bg-warning/15',
                  )}
                >
                  {selectedDeadline.fits
                    ? t('cropWorkbench.deadlineFits')
                    : t('cropWorkbench.deadlineMisses', { time: formatDeadlineFinish(selectedDeadline, t) })}
                </span>
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" onClick={() => setSelectedComboId(null)}>
                  {t('cropWorkbench.wizardReselect')}
                </Button>
                <Button onClick={() => onApply(selectedCombo.items, selectedCombo.evalResult.outputBags)}>
                  {t('cropWorkbench.wizardApply')}
                </Button>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              {combos.map((combo) => (
                <button
                  key={combo.id}
                  type="button"
                  onClick={() => setSelectedComboId(combo.id)}
                  className="block w-full space-y-2 rounded-xl border border-border bg-bg-secondary p-3 text-left transition-colors hover:border-accent/60"
                >
                  <span className="flex flex-wrap items-start justify-between gap-2">
                    <span>
                      <span className="block text-sm font-bold text-text-primary">
                        {t(`chrome.crop.combo.${combo.titleKey}`)}
                      </span>
                      <span className="mt-0.5 block text-xs text-text-secondary">
                        {t(`chrome.crop.combo.${combo.noteKey}`)}
                      </span>
                    </span>
                    <span className="rounded-lg border border-accent/45 bg-accent/10 px-2 py-1 text-xs font-semibold text-text-primary">
                      {t('cropWorkbench.wizardChooseCombo')}
                    </span>
                  </span>
                  <span className="flex flex-wrap gap-1.5">
                    {combo.items.map((it, i) => {
                      const mat = FERTILIZER_MATERIALS.find((m) => m.id === it.materialId);
                      return (
                        <span key={i} className="rounded-lg border border-border bg-bg-primary px-2 py-0.5 text-xs font-medium text-text-primary">
                          {mat ? matName(mat) : it.materialId} ({rankLabels[it.rank]}) ×{it.count}
                        </span>
                      );
                    })}
                  </span>
                  <span className="flex flex-wrap items-center gap-2 text-caption font-mono text-text-secondary tabular-nums">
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
                    <span className="font-semibold text-text-primary">
                      {t('cropWorkbench.bagsCount', { count: combo.evalResult.outputBags })}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          )}
          {!selectedCombo && (
            <div className="flex justify-between">
              <Button
                variant="secondary"
                onClick={() => {
                  setSelectedComboId(null);
                  setStep(2);
                }}
                icon={<ArrowLeft className="size-3.5" />}
              >
                {t('cropWorkbench.wizardPrev')}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
