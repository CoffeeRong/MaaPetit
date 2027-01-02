/** 今天谁的格连商店在卖这几样：每样搜一次聚合站。店每天刷新，结果只在查的那一天有效。按区服查询 */
import type { AggregatorSource } from '@/catalog/aggregatorSource';
import { fetchSellers } from './shopSellersService';
import { aggregatorWindowKey, getItemStarCode, isStillOpen, type AggregatorListData } from '@/catalog/listing';
import { normalizeVisitStarCode } from '@/catalog/starCode';
import { loggers } from '@/utils/logger';
import { aggregatorFetch } from './aggregatorService';

const LISTINGS_PER_ITEM = 50;
/** 连着几样都查不了，就不再往下查 */
const MAX_FAILURES = 2;

/** 店里的今天 */
export const shopDay = (source: AggregatorSource = 'cn') => aggregatorWindowKey('shop_items', Date.now(), source);

export interface OffersToday {
  /** 实际发起过查询的条目，不包含连续失败后跳过的。 */
  names: ReadonlyMap<string, string>;
  /** 哪一天的店：过了刷新时间就作废 */
  day: string;
  /** 查完的时间，毫秒 */
  at: number;
  /** 星空码 → 卖哪些 */
  offers: ReadonlyMap<string, ReadonlySet<string>>;
  /** 网络出错没查成的 */
  failed: readonly string[];
}

interface ShoppingQuery {
  source: AggregatorSource;
  language: string;
  cancelled: () => boolean;
}

/** 购物清单与单件查看卖家共用本地化名称和跨页查询。愿望单仍用国服图鉴原名。 */
async function sellersOf(name: string, day: string, query?: ShoppingQuery): Promise<string[]> {
  if (query) {
    const { rows } = await fetchSellers(undefined, name, query.source, query.language, 0, query.cancelled, true);
    return rows.filter(isStillOpen).map(row => normalizeVisitStarCode(getItemStarCode(row))).filter(Boolean);
  }
  const response = await aggregatorFetch<AggregatorListData>({ endpoint: 'shop_items', search: name, page: 1, limit: LISTINGS_PER_ITEM });
  if (response.stale || response.windowKey !== day) throw new Error('不是今天的数据');
  return (response.data.items ?? [])
    .filter((listing) => String(listing.item_name ?? '').trim() === name && isStillOpen(listing))
    .map((listing) => normalizeVisitStarCode(getItemStarCode(listing)))
    .filter(Boolean);
}

/** `names`：清单键 → 商品名。每查完一样，用 `onProgress` 说查了几样 */
export async function offersToday(names: ReadonlyMap<string, string>, onProgress: (done: number) => void, query?: ShoppingQuery): Promise<OffersToday> {
  const day = shopDay(query?.source);
  const offers = new Map<string, Set<string>>();
  const failed: string[] = [];
  const attempted = new Map<string, string>();
  let failures = 0;
  let done = 0;
  for (const [id, name] of names) {
    if (failures >= MAX_FAILURES || query?.cancelled() || shopDay(query?.source) !== day) break;
    attempted.set(id, name);
    try {
      for (const star of await sellersOf(name, day, query)) offers.set(star, (offers.get(star) ?? new Set()).add(id));
      failures = 0;
    } catch (error) {
      loggers.app.warn('查谁的店在卖失败:', error);
      failed.push(id);
      failures++;
    }
    if (query?.cancelled()) break;
    onProgress(++done);
  }
  // 愿望单沿用“没查成”的合并提示，购物清单另列尚未查询的商品。
  if (!query) for (const id of names.keys()) if (!attempted.has(id)) failed.push(id);
  return { day, at: Date.now(), offers, failed, names: attempted };
}
