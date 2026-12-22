import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, Clock, Coins } from 'lucide-react';
import { handbookControl, handbookSelected } from '@/components/handbook/HandbookUI';
import { Slider } from '@/components/ui/Slider';
import { useCropLabels } from './useCropLabels';
import { useAppStore } from '@/stores/appStore';
import { cropMarketWindowInfo } from '@/stores/accountStateStore';
import { CROP_CATALOG, CROP_MARKET_CONSTANTS, evaluateCropMarketPlan, type MarketPlanResult } from '@/utils/cropPlanting';

const marketCrops = CROP_CATALOG.filter(crop => crop.inCropMarket);

function MarketWindow() {
  const { t } = useTranslation();
  const server = useAppStore(state => state.gameServer);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const marketWindow = cropMarketWindowInfo(now, server);
  return (
    <div className="mp-surface p-4 flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2.5">
        <Clock className="h-5 w-5 text-accent" />
        <span className="text-sm font-bold text-text-primary">
          {t('cropWorkbench.marketWindowLabel')} · {marketWindow.label}
        </span>
        <span className="rounded-lg bg-accent/12 px-2.5 py-1 text-xs font-semibold text-text-primary tabular-nums">
          {t('cropWorkbench.marketNextReset', {
            next: marketWindow.nextLabel,
            countdown: marketWindow.countdown,
          })}
        </span>
      </div>
      <span className="text-xs text-text-secondary">
        {t('cropWorkbench.marketLimitsRule', {
          daily: CROP_MARKET_CONSTANTS.dailyTotalLimit,
          own: CROP_MARKET_CONSTANTS.ownPerCropLimit,
          friend: CROP_MARKET_CONSTANTS.friendPerCropLimit,
        })}
      </span>
    </div>
  );
}

function PriceSlider({ label, percent, unitPrice, onChange }: {
  label: string;
  percent: number;
  unitPrice: number;
  onChange: (value: number) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-text-primary">
        <span className="font-semibold">{label}</span>
        <span className="font-mono font-bold tabular-nums">
          {percent}% ({unitPrice} {t('cropWorkbench.coinUnit')})
        </span>
      </div>
      <Slider label={label} min={100} max={300} step={5} percent value={percent}
        onChange={onChange} className="w-full" />
    </div>
  );
}

export function useMarketInputs() {
  const [values, setValues] = useState({
    crop: marketCrops[1] ?? marketCrops[0],
    quantity: 60,
    isCurrentPeriod: true,
    ownPricePct: 135,
    friendPricePct: 240,
    dailyUsedSoFar: 0,
    useKingUnit: false,
  });
  const update = (changes: Partial<typeof values>) => setValues(prev => ({ ...prev, ...changes }));
  return { values, update };
}

export function MarketPanel({ inputs }: { inputs: ReturnType<typeof useMarketInputs> }) {
  const { t, cropName } = useCropLabels();
  const { values, update } = inputs;
  const marketPlan = useMemo(() => evaluateCropMarketPlan(values), [values]);

  return (
    <div className="@container space-y-4">
      <MarketWindow />
      <div className="grid grid-cols-1 gap-4 @[790px]:grid-cols-2">
        <div className="mp-surface min-w-0 space-y-4 p-4">
          <fieldset className="min-w-0">
            <legend className="mb-2 text-xs font-semibold text-text-secondary">
              {t('cropWorkbench.marketSelectCrop')}
            </legend>
            <div className="flex flex-wrap gap-1.5">
              {marketCrops.map(crop => (
                <button
                  key={crop.seedId}
                  type="button"
                  aria-pressed={crop.seedId === values.crop.seedId}
                  onClick={() => update({ crop })}
                  className={clsx(handbookControl, crop.seedId === values.crop.seedId && handbookSelected)}
                >
                  {cropName(crop)}
                </button>
              ))}
            </div>
          </fieldset>

          <div className="grid grid-cols-2 items-end gap-3">
            <label className="grid gap-1 text-xs font-semibold text-text-secondary">
              {t('cropWorkbench.marketInventoryQty')}
              <input
                type="number"
                min={0}
                max={500}
                value={values.quantity}
                onChange={event => update({ quantity: Math.max(0, Math.trunc(Number(event.target.value) || 0)) })}
                className="min-w-0 w-full rounded-lg border border-border bg-bg-secondary px-3 py-2 text-sm font-mono font-bold text-text-primary"
              />
            </label>
            <label className="grid gap-1 text-xs font-semibold text-text-secondary">
              {t('cropWorkbench.marketDailyUsed')}
              <input
                type="number"
                min={0}
                max={CROP_MARKET_CONSTANTS.dailyTotalLimit}
                value={values.dailyUsedSoFar}
                onChange={event => update({
                  dailyUsedSoFar: Math.max(0, Math.min(
                    CROP_MARKET_CONSTANTS.dailyTotalLimit, Math.trunc(Number(event.target.value) || 0),
                  )),
                })}
                className="min-w-0 w-full rounded-lg border border-border bg-bg-secondary px-3 py-2 text-sm font-mono font-bold text-text-primary"
              />
            </label>
          </div>

          <PriceSlider label={t('cropWorkbench.ownPriceLabel')} percent={values.ownPricePct}
            unitPrice={marketPlan.ownUnitPrice} onChange={ownPricePct => update({ ownPricePct })} />
          <PriceSlider label={t('cropWorkbench.friendPriceLabel')} percent={values.friendPricePct}
            unitPrice={marketPlan.friendUnitPrice} onChange={friendPricePct => update({ friendPricePct })} />

          <div className="flex flex-wrap items-center gap-4 pt-2 border-t border-border/60 text-xs">
            <label className="inline-flex items-center gap-2 font-medium text-text-primary cursor-pointer">
              <input
                type="checkbox"
                checked={values.isCurrentPeriod}
                onChange={(e) => update({ isCurrentPeriod: e.target.checked })}
                className="h-3.5 w-3.5 rounded"
              />
              <span>{t('cropWorkbench.isCurrentPeriodLabel')}</span>
            </label>
            <label className="inline-flex items-center gap-2 font-medium text-text-primary cursor-pointer">
              <input
                type="checkbox"
                checked={values.useKingUnit}
                onChange={(e) => update({ useKingUnit: e.target.checked })}
                className="h-3.5 w-3.5 rounded"
              />
              <span>{t('cropWorkbench.useKingPriceLabel')}</span>
            </label>
          </div>
        </div>
        <MarketResults marketPlan={marketPlan} />
      </div>
    </div>
  );
}

function MarketResults({ marketPlan }: { marketPlan: MarketPlanResult }) {
  const { t, lang } = useCropLabels();
  return (
    <div className="min-w-0 space-y-4">
      <div
        className={clsx(
          'rounded-2xl border p-4 flex items-start gap-2.5 text-sm leading-relaxed',
          marketPlan.adviceTone === 'success'
            ? 'border-success/40 bg-success/10 text-text-primary'
            : marketPlan.adviceTone === 'warning'
              ? 'border-warning/40 bg-warning/10 text-text-primary'
              : 'border-accent/40 bg-accent/10 text-text-primary',
        )}
      >
        <Coins className="h-5 w-5 mt-0.5 shrink-0" />
        <span className="font-medium">
          {marketPlan.adviceLocalized(lang)}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-3 @[340px]:grid-cols-2">
        <div className="mp-surface p-4">
          <p className="text-xs text-text-secondary">
            {t('cropWorkbench.totalRevenueLabel')}
          </p>
          <p className="mt-1 text-xl font-bold @[460px]:text-2xl text-text-primary tabular-nums">
            {marketPlan.totalRevenue.toLocaleString(lang)}{' '}
            <span className="text-xs font-medium text-text-secondary">
              {t('cropWorkbench.coinUnit')}
            </span>
          </p>
        </div>
        <div className="mp-surface p-4">
          <p className="text-xs text-text-secondary">
            {t('cropWorkbench.friendGainLabel')}
          </p>
          <p className="mt-1 text-xl font-bold @[460px]:text-2xl text-text-primary tabular-nums">
            +{marketPlan.friendExtraGain.toLocaleString(lang)}
          </p>
        </div>
        <div className="mp-surface p-4">
          <p className="text-xs text-text-secondary">
            {t('cropWorkbench.dispatchSplitLabel')}
          </p>
          <p className="mt-1 text-base font-bold text-text-primary tabular-nums">
            {t('cropWorkbench.dispatchSplitVal', {
              own: marketPlan.sellOwnCount,
              friend: marketPlan.sellFriendCount,
            })}
          </p>
        </div>
        <div className="mp-surface p-4">
          <p className="text-xs text-text-secondary">
            {t('cropWorkbench.remainingStockLabel')}
          </p>
          <p className="mt-1 text-base font-bold text-text-primary tabular-nums">
            {marketPlan.remainingCount}
          </p>
        </div>
      </div>

      {marketPlan.nonCurrentLoss > 0 && (
        <div className="rounded-xl border border-error/35 bg-error/10 p-3 text-xs text-text-primary flex items-start gap-2">
          <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
          <span>
            {t('cropWorkbench.nonCurrentLossWarn', {
              loss: marketPlan.nonCurrentLoss.toLocaleString(lang),
            })}
          </span>
        </div>
      )}
    </div>
  );
}
