/** 愿望单「格连商店」标题下面的「去哪几家买」：点了才查，列出今天跑得最少的几家店 */
import { useEffect, useMemo, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { nextGameDay } from '@/catalog/gameClock';
import { useStarVisitAvailability } from '@/hooks/useStarVisitAvailability';
import { useStarVisitStore } from '@/services/starVisitService';
import { shopDay } from '@/services/shopOffersService';
import { findShops, markBought, shopsToday, skipShop, useWishShops, type ShopSearch } from '@/flows/wishShops';
import { useAppStore } from '@/stores/appStore';
import { DAILY_PURCHASES } from '@/records/purchases';
import { setPurchasesLeft, usePurchasesLeft } from '@/records/purchases/store';
import { useWishlistStore } from '@/records/wishlist/store';
import { sourceForServer } from '@/catalog/aggregatorSource';
import { livingItemName } from '@/catalog/livingCatalog';
import type { ShopStop } from '@/records/purchases';
import { StarCode } from '@/components/items/StarCode';
import { ShopQuota, ShopStopRow } from '@/components/items/ShopStopRow';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { RecordLine } from '@/components/items/RecordLine';
import { copyTextToClipboard } from '@/utils/clipboard';
import { notifyToast } from '@/utils/notifyToast';
import { nameList } from '@/utils/uiText';

export function WishShops() {
  const { t, i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? i18n.language;
  const wishes = useWishlistStore(({ record }) => record?.wishes);
  const day = shopDay();
  const { left: known, most, reading, notice } = usePurchasesLeft(day);
  // 不知道给友邻买过几件时照没买过的排，下面写着
  const left = known ?? most;
  const source = useAppStore((state) => sourceForServer(state.gameServer));
  const { progress, search, skipped } = useWishShops();
  const today = search?.day === day ? search : null;
  useNextDay(today?.day ?? (left < DAILY_PURCHASES ? day : ''));
  const { stops, unsold, failed } = useMemo(
    () => (today ? shopsToday(today, skipped, wishes ?? {}, left) : { stops: [], unsold: [], failed: [] }),
    [today, skipped, wishes, left],
  );
  // 国际服的数据源结构不同，还没有做
  if (source !== 'cn') return null;

  const names = (ids: readonly string[]) => nameList(ids.map((id) => livingItemName(today!.items.get(id)!, language)));
  const pieces = stops.reduce((sum, { items }) => sum + items.reduce((count, item) => count + item.count, 0), 0);

  return (
    <div className="space-y-2 border-b border-border/60 pb-3" data-wish-shops>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <button type="button" className="mp-btn mp-btn-sm" disabled={progress !== null} onClick={() => void findShops()} data-wish-shops-find>
          {progress && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {t(progress ? 'handbook.living.shops.searching' : today ? 'handbook.living.shops.again' : 'handbook.living.shops.find', progress ?? {})}
        </button>
        <ShopQuota left={left} change={count => setPurchasesLeft(shopDay(), count)} disabled={reading} />
      </div>
      <RecordLine notice={notice} />
      {search && !today && !progress && (
        <p role="note" className="text-sm text-text-secondary" data-wish-shops-expired>{t('handbook.living.shops.expired')}</p>
      )}
      {today && !progress && (
        <>
          <p className="text-sm font-semibold text-text-primary" data-wish-shops-summary>
            {stops.length
              ? t('handbook.living.shops.summary', { pieces, shops: stops.length })
              : t(!left ? 'handbook.living.shops.usedUp' : 'handbook.living.shops.none')}
          </p>
          {stops.length > 0 && (
            <ol className="divide-y divide-border/60">
              {stops.map((stop) => <Stop key={stop.star} stop={stop} search={today} language={language} />)}
            </ol>
          )}
          <p className="text-caption text-text-secondary">
            {t('handbook.living.shops.checked', { time: new Date(today.at).toLocaleTimeString(language, { hour: '2-digit', minute: '2-digit' }) })}
            {unsold.length > 0 && ` ${t('handbook.living.shops.unsold', { names: names(unsold) })}`}
            {failed.length > 0 && ` ${t('handbook.living.shops.failed', { names: names(failed) })}`}
          </p>
        </>
      )}
    </div>
  );
}

/** 画面上有哪一天的结果或件数，就等到下一次刷新时重画，把它收起来；空串表示没有要等的 */
function useNextDay(day: string): void {
  const [, wake] = useState(0);
  useEffect(() => {
    if (!day) return undefined;
    const timer = window.setTimeout(() => wake((count) => count + 1), nextGameDay() - Date.now() + 1000);
    return () => window.clearTimeout(timer);
  }, [day]);
}

function Stop({ stop, search, language }: { stop: ShopStop; search: ShopSearch; language: string }) {
  const { t } = useTranslation();
  const { star, items } = stop;
  const starVisit = useStarVisitStore();
  const availability = useStarVisitAvailability();
  const copy = async () => {
    if (await copyTextToClipboard(star)) notifyToast('success', t('aggregator.copied'));
    else notifyToast('error', t('aggregator.copyFailed'));
  };
  return (
    <ShopStopRow stop={stop}
      code={<StarCode code={star} onCopy={() => void copy()} starVisit={starVisit} availability={availability} />}
      renderItem={id => {
        const item = search.items.get(id);
        return item && <><HandbookItemIcon name={item.name} size={24} />{livingItemName(item, language)}</>;
      }}
      onBuy={() => markBought(items)} onSkip={() => skipShop(star)}
      boughtHint={t('handbook.living.shops.boughtHint')} />
  );
}
