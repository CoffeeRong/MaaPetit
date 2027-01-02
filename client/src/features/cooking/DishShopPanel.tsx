import { stopCookingRun, useCookingRun } from '@/flows/cookingRun';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CheckCheck, Clock, Coins, Info, RefreshCw, RotateCcw, ScanLine, Square, Timer, Utensils, Zap } from 'lucide-react';
import { dishScanAvailable, restoreDishPlan, scanDishes, selectDishes, useDishShop } from '@/flows/dishShop';
import { planDishes, type DishScan } from '@/records/dishShop';
import { recipeById } from '@/catalog/handbookCooking';
import { PolicyNumber, type PolicyControl } from './DishPolicy';
import { DishTable } from './DishTable';
import { SwitchTrack } from '@/components/ui/SwitchTrack';
import { Segmented } from '@/components/ui/Segmented';

function ScanTime({ food }: { food: DishScan }) {
  const { t, i18n } = useTranslation();
  const elapsedMs = useDishShop(state => state.foodElapsedMs);
  const time = new Date(food.time).toLocaleString(i18n.language, { dateStyle: 'short', timeStyle: 'short' });
  const measured = elapsedMs !== null;
  const hint = [measured && t('dishShop.timingHint'), time, food.skipped && t('dishShop.skipped', { count: food.skipped })]
    .filter(Boolean).join('\n');
  const duration = measured
    ? (elapsedMs / 1000).toLocaleString(i18n.language, {
      style: 'unit', unit: 'second', minimumFractionDigits: 2, maximumFractionDigits: 2,
    }) : time;
  return (
    <span tabIndex={0} data-mp-tooltip={hint} aria-label={duration + ' ' + hint}
      className="inline-flex items-center gap-1.5 whitespace-nowrap font-semibold tabular-nums">
      {measured ? <Timer size={16} className="text-success" /> : <Clock size={16} className="text-text-muted" />}
      {duration}
    </span>
  );
}

function StopButton() {
  const { t } = useTranslation();
  const { kind, stopping, message } = useCookingRun();
  const scanning = kind === 'foodScan';
  return (
    <button className={scanning ? 'mp-btn mp-btn-sm mp-btn-danger' : 'mp-btn mp-btn-danger'}
      disabled={stopping} onClick={stopCookingRun} data-mp-tooltip={message}>
      <Square size={scanning ? 14 : 16} /> {t(scanning ? 'cookingWorkbench.inventoryScanStop' : 'dishShop.stopSelecting')}
    </button>
  );
}

export function DishShopPanel() {
  const { t } = useTranslation();
  const { food } = useDishShop();
  const { kind } = useCookingRun();
  const available = dishScanAvailable();
  useEffect(() => { void restoreDishPlan(); }, []);
  // Only the panel that received the click can observe the result's first paint.
  const pending = useRef<{ scan: string; startedAt: number } | null>(null);
  useLayoutEffect(() => {
    const timing = pending.current;
    if (!timing || timing.scan !== food?.scan) return;
    pending.current = null;
    if (document.hidden) return;
    let task: number | undefined;
    const frame = requestAnimationFrame(() => {
      task = window.setTimeout(() => {
        if (useDishShop.getState().food !== food || document.hidden) return;
        useDishShop.setState({ foodElapsedMs: performance.now() - timing.startedAt });
      }, 0);
    });
    const cancel = () => {
      cancelAnimationFrame(frame);
      clearTimeout(task);
    };
    document.addEventListener('visibilitychange', cancel, { once: true });
    return () => {
      document.removeEventListener('visibilitychange', cancel);
      cancel();
    };
  }, [food]);
  const scanning = kind === 'foodScan';
  const scan = scanning ? <StopButton /> : (
    <button className="mp-btn mp-btn-sm" disabled={!available || !!kind}
      data-mp-tooltip={t('dishShop.hint')} onClick={event => {
        const scan = crypto.randomUUID();
        pending.current = { scan, startedAt: event.timeStamp };
        void scanDishes(scan);
      }}>
      {food ? <RefreshCw size={15} /> : <ScanLine size={16} />} {t(food ? 'dishShop.rescan' : 'dishShop.scan')}
    </button>
  );
  return (
    <section className="@container flex shrink-0 flex-col gap-3 text-sm text-text-primary">
      {food?.dishes.length ? (
        <Planner key={food.scan} food={food} disabled={!available || !!kind} scan={scan} />
      ) : <div className="flex flex-col items-center gap-4 py-16 text-center">
        <ScanLine size={36} className="text-accent" />
        <p className="max-w-md leading-relaxed text-text-secondary">
          {!available ? t('dishShop.windows') : t(food ? 'dishShop.empty' : 'dishShop.hint')}
        </p>
        {food && !scanning && <ScanTime food={food} />}
        {scan}
      </div>}
    </section>
  );
}

function Planner({ food, disabled, scan }: { food: DishScan; disabled: boolean; scan: React.ReactNode }) {
  const { t } = useTranslation();
  const { kind } = useCookingRun();
  const { draft: { mode, values, buff, miracle, edits }, editPlan } = useDishShop();
  const protection = useMemo(() => {
    const reasons = new Map<number, string>();
    for (const dish of food.dishes) {
      const labels = [];
      if (buff && dish.buff) labels.push(t('dishShop.buffKeep'));
      if (miracle && recipeById.get(dish.name)?.category === 'miracle') labels.push(t('dishShop.miracleKeep'));
      if (labels.length) reasons.set(dish.slot, labels.join(', '));
    }
    return reasons;
  }, [food, buff, miracle, t]);
  const [preview, setPreview] = useState<number | null>(null);
  const saved = Number(values[mode]);
  const value = preview ?? saved;
  const control: PolicyControl = {
    value, mode, disabled, preview: setPreview,
    commit(next) {
      setPreview(null);
      editPlan({ values: { ...values, [mode]: String(next) } });
    },
  };
  const baseline = useMemo(() => planDishes(food.dishes, { mode, value: saved }, protection, edits),
    [food, mode, saved, protection, edits]);
  const plan = preview === null ? baseline : planDishes(food.dishes, { mode, value }, protection, edits);
  const short = mode === 'reserve' && plan.stamina < value;
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="inline-flex items-center gap-2">
          <Segmented size="sm" value={mode} onChange={mode => editPlan({ mode })} options={[
            { value: 'ratio', label: t('dishShop.efficiency'), disabled }, { value: 'reserve', label: t('dishShop.reserve'), disabled },
          ]} />
          {mode === 'ratio' && <span>{t('dishShop.keep')}</span>}
          <PolicyNumber key={mode} control={control} />
          <span tabIndex={0} data-mp-tooltip={t(mode === 'ratio' ? 'dishShop.ratioHint' : 'dishShop.reserveHint')}>
            <Info size={15} className="text-text-muted" />
          </span>
        </div>
        {([['buffKeep', 'buff', buff], ['miracleKeep', 'miracle', miracle]] as const).map(([key, field, on]) =>
          <button key={key} type="button" role="switch" aria-checked={on}
            className="inline-flex items-center gap-2" disabled={disabled} onClick={() => editPlan({ [field]: !on })}>
            <SwitchTrack compact checked={on} /> {t('dishShop.' + key)}
          </button>)}
        <div className="ml-auto flex items-center gap-3">
          <ScanTime food={food} />
          {scan}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 tabular-nums">
        {([[Zap, 'stamina', plan.stamina], [Utensils, 'count', plan.count], [Coins, 'coins', plan.coins]] as const)
          .map(([Icon, key, number]) => <div key={key} className="flex items-center gap-2">
            <Icon size={17} className={key === 'stamina' ? 'text-success' : key === 'coins' ? 'text-warning' : 'text-accent'} />
            <span className="text-text-secondary">{t('dishShop.' + key)}</span>
            <strong className="text-lg">{number.toLocaleString()}</strong>
          </div>)}
        {short && <span role="alert">{t('dishShop.shortage')}</span>}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
          {edits.size > 0 && <button aria-label={t('dishShop.reset')} data-mp-tooltip={t('dishShop.reset')}
            className="mp-btn mp-btn-sm mp-btn-ghost" disabled={disabled} onClick={() => editPlan({ edits: new Map() })}>
            <RotateCcw size={14} />
          </button>}
          {kind === 'foodSelect' ? <StopButton /> : (
            <button className="mp-btn mp-btn-primary" disabled={disabled || preview !== null || !plan.count || short}
              onClick={() => void selectDishes(food.scan, plan.sell, mode === 'reserve' ? Math.ceil(value) : 0)}>
              <CheckCheck size={16} /> {t('dishShop.select')}
            </button>
          )}
        </div>
      </div>
      <DishTable {...{ plan, baseline, control, protection }} />
    </>
  );
}
