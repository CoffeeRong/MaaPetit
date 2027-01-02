import { ChevronDown, ChevronUp, Loader2, RefreshCw, Store, Undo2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { useShoppingStops } from '@/flows/shoppingStops';
import { MAX_SHOP_ITEMS, type ShoppingAllocation } from '@/records/purchases';
import { ShopQuota, ShopStopRow } from '@/components/items/ShopStopRow';
import { RecordLine } from '@/components/items/RecordLine';
import { Button } from '@/components/ui/Button';
import { nameList } from '@/utils/uiText';
import { listingIcons } from './listingIcons';
import { AggregatorItemVisual } from './AggregatorItemVisual';
import type { CodeRenderer } from './SellerCodes';

export function ShoppingStatus({ reminderOnly, allocation }: { reminderOnly: boolean; allocation?: ShoppingAllocation }) {
  const { t } = useTranslation();
  if (!reminderOnly && !allocation) return null;
  return <div className="flex flex-wrap gap-x-2 text-caption text-text-secondary">
    {reminderOnly && t('aggregator.route.reminderOnly')}
    {allocation?.stop && <span className="text-accent">{t('aggregator.route.stop', { number: allocation.stop, count: allocation.count })}</span>}
    {allocation?.reason && <span className="text-warning">{t(`aggregator.route.${allocation.reason}`)} ×{allocation.missing}</span>}
  </div>;
}

export function ShoppingRoute({ route, nameOf, renderCode }: {
  route: ReturnType<typeof useShoppingStops>;
  nameOf: (name: string) => string;
  renderCode: CodeRenderer;
}) {
  const { t, i18n } = useTranslation();
  const { expanded, progress, wants, search, plan, notice, left, receipt, conflict } = route;
  if (!wants.size && !receipt && !conflict) return null;
  return <div className="mp-card mb-3 space-y-2 px-3 py-3" data-shopping-route>
    {wants.size > 0 && <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <button type="button" className="mp-btn mp-btn-sm" data-route-find disabled={!!progress || left === null}
        aria-expanded={expanded} onClick={route.toggle}>
        {progress ? <Loader2 size={15} className="animate-spin" /> : <Store size={15} />}
        {progress ? t('handbook.living.shops.searching', progress) : t('handbook.living.shops.find')}
        {search && (expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />)}
      </button>
      {left !== null && <ShopQuota left={left} change={route.quota} />}
      <div className="ms-auto flex flex-wrap gap-2">
        {expanded && route.skipped.size > 0 && <Button size="sm" variant="quiet" onClick={route.restore}>{t('aggregator.route.restore')}</Button>}
        {expanded && search && <Button size="sm" variant="quiet" icon={<RefreshCw size={14} />} onClick={() => void route.find()}>
          {t('handbook.living.shops.again')}
        </Button>}
      </div>
    </div>}
    <RecordLine notice={notice} />
    {conflict && <p role="alert" className="text-caption text-warning">{t('aggregator.route.conflict')}</p>}
    {receipt && <div role="status" className="flex flex-wrap items-center justify-between gap-1 text-caption text-text-secondary">
      {t('aggregator.route.recorded', { count: receipt.pieces, charged: receipt.charged })}
      <Button size="sm" icon={<Undo2 size={14} />} onClick={route.undo} data-route-undo>{t('common.undo')}</Button>
    </div>}
    {expanded && wants.size > 0 && plan && search && <>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <strong>{plan.pieces
          ? t('handbook.living.shops.summary', { pieces: plan.pieces, shops: plan.stops.length })
          : t(!left && plan.gaps.has('overLimit') ? 'handbook.living.shops.usedUp' : 'aggregator.route.none')}</strong>
        <span className="text-caption text-text-secondary">
          {plan.pieces > plan.charged && <>{t('aggregator.route.charged', { charged: plan.charged })} · </>}
          {plan.total > plan.pieces && <>{t('aggregator.route.summary', { total: plan.total, missing: plan.total - plan.pieces })} · </>}
          {t('handbook.living.shops.checked', { time: new Date(search.at).toLocaleTimeString(i18n.language, { hour: '2-digit', minute: '2-digit' }) })}
        </span>
      </div>
      {plan.stops.length > 0 && <ol className="divide-y divide-border">
        {plan.stops.map((stop, i) => <ShopStopRow key={stop.star} stop={stop} number={i + 1}
          code={renderCode(stop.star)}
          renderItem={id => {
            const name = wants.get(id)!.itemName;
            return <><AggregatorItemVisual language={i18n.language} variant="compact" icons={listingIcons('shop', { item_name: name })} />{nameOf(name)}</>;
          }}
          onBuy={() => route.buy(stop)} onSkip={() => route.skip(stop.star)}
          boughtHint={t('aggregator.route.boughtHint')} />)}
      </ol>}
      {[...plan.gaps].map(([reason, items]) => <div key={reason} className="flex flex-wrap items-center gap-x-2 rounded-md bg-bg-secondary px-2 py-1 text-caption">
        <span className="font-semibold text-warning">{t(`aggregator.route.${reason}`)}</span>
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{nameList(items.slice(0, 4).map(({ name, count }) => `${nameOf(name)} ×${count}`))}{items.length > 4 && '…'}</span>
        {reason === 'failed' && <Button size="sm" onClick={() => void route.find()}>{t('common.retry')}</Button>}
      </div>)}
      {plan.gaps.has('unchecked') && <p className="text-caption text-text-secondary">{t('aggregator.route.queryLimit', { count: MAX_SHOP_ITEMS })}</p>}
      {plan.pieces > 0 && <p className="text-caption text-text-secondary">{t('aggregator.route.boughtHint')}</p>}
    </>}
  </div>;
}
