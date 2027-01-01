import { craftProfit } from '@/catalog/craftProfit';
import { handbookReactions, livingGiftReactions } from '@/catalog/giftReactions';
import { flag } from '@/catalog/handbookFilters';
import type { LivingCatalog, LivingItem } from '@/catalog/livingCatalog';
import { livingTags, matchesLivingQuery } from '@/catalog/livingTags';
import { livingWayGroup } from '@/catalog/livingWayGroups';
import { neighborVersionId } from '@/catalog/neighborVersion';
import {
  browse, hasGifts, limitChildren, progressOf, replaceRow, type HandbookRow, type Selection,
} from '@/records/handbookFilters';
import { entryOf, type Inventory } from '@/records/inventory';
import { countMarked, isMarked, missingFirst, type Marked } from '@/records/marks';

export type LivingSort = 'default' | 'missingFirst' | 'qualityDesc' | 'priceAsc' | 'profitDesc';

/** 这份图鉴能用的排序：都不能自己做的（服饰）没有制作收益 */
export function livingSorts(catalog: LivingCatalog): LivingSort[] {
  const profit = catalog.items.some((item) => item.craft) ? ['profitDesc' as const] : [];
  return ['default', 'missingFirst', 'qualityDesc', 'priceAsc', ...profit];
}

/** 做一件多得多少碎钱；算不出的放最后 */
function profit(item: LivingItem): number {
  const crafted = craftProfit(item);
  return crafted ? crafted.sell - crafted.materials : Number.NEGATIVE_INFINITY;
}

/** 只排序本次筛出的数组。 */
function sortLiving(found: LivingItem[], sortBy: LivingSort, owned: Marked, neighborVersion: boolean): LivingItem[] {
  // 各处的货币不一样，比不了；只按格连商店的价格排，不在那里卖的放最后
  const price = neighborVersion ? 'neighborPrice' : 'glenn';
  const coins = (item: LivingItem) => item[price] ?? Number.POSITIVE_INFINITY;
  switch (sortBy) {
    case 'missingFirst':
      return found.sort((a, b) => missingFirst(isMarked(owned, String(a.id)), isMarked(owned, String(b.id))));
    case 'qualityDesc':
      return found.sort((a, b) => b.quality - a.quality);
    case 'priceAsc':
      return found.sort((a, b) => (coins(a) === coins(b) ? 0 : coins(a) - coins(b)));
    case 'profitDesc':
      return found.sort((a, b) => (profit(a) === profit(b) ? 0 : profit(b) - profit(a)));
    default:
      return found;
  }
}

const children = { category: ['kind', 'sub'], kind: ['sub'], wayGroup: ['way'] };

const forNeighbors = (s: Selection) => !!s.tags.size?.include.length || hasGifts(s);

/** 同一个条件能从面板、下拉菜单和已选标签修改。只清掉失去上级的细分，保留其余正选和反选。 */
export function changeLivingTags(catalog: LivingCatalog, selection: Selection, key: string) {
  if (key === 'wayGroup' && selection.tags.way) {
    const groups = selection.tags.wayGroup?.include ?? [];
    const valid = (way: string) => groups.includes(livingWayGroup(catalog.id, way));
    const { include, exclude } = selection.tags.way;
    return replaceRow(selection, 'way', include.filter(valid), exclude.filter(valid));
  }
  if ((key === 'kind' && selection.tags.sub) || (key === 'category' && selection.tags.kind)) {
    // 去掉大类只会放宽范围。类型可以单独筛选，细分却必须有选中的类型。
    const rows = catalog.items.map(item => livingTags(catalog, item));
    const next = key === 'category' && selection.tags.category?.include.length
      ? limitChildren(selection, key, children, rows) : selection;
    return limitChildren(next, 'kind', children, rows);
  }
  if (catalog.id === 'clothing' && forNeighbors(selection) && selection.tags.neighbor?.exclude.length) {
    return replaceRow(selection, 'neighbor');
  }
  return selection;
}

/** 主项的单选会保留仍有效的细分，例如选了电视购盲盒后，电视购一项应显示盲盒数。 */
function countRetained(
  catalog: LivingCatalog, selection: Selection, rows: readonly HandbookRow<LivingItem>[],
  accepts: (item: LivingItem) => boolean, result: ReturnType<typeof browse<LivingItem>>,
) {
  // 「全部」只取消大类。保留类型时，不能把整个图鉴的数量写在「全部」上。
  if (selection.tags.kind) {
    result.totals.category = selection.tags.category
      ? browse(rows, replaceRow(selection, 'category'), accepts).found.length
      : result.found.length;
  }
  for (const [parent, keys] of Object.entries(children)) {
    if (!keys.some(key => selection.tags[key])) continue;
    const counts = result.singleCounts[parent];
    for (const id of counts.keys()) {
      const next = changeLivingTags(catalog, replaceRow(selection, parent, [id]), parent);
      if (!keys.some(key => next.tags[key])) continue;
      const candidates = rows.filter(row => row.tags[parent]?.includes(id));
      counts.set(id, browse(candidates, next, accepts).found.length);
    }
  }
}

export function browseLiving(
  catalog: LivingCatalog, selection: Selection, query: string, language: string, sortBy: LivingSort,
  owned: Marked, inventory: Inventory | null, wishes: ReadonlySet<string> | null,
) {
  const clothing = catalog.id === 'clothing';
  const version = clothing && (!!selection.tags.neighbor?.include.length || forNeighbors(selection));
  const groups = selection.tags.wayGroup?.include;
  const scanned = inventory?.looks[catalog.id];
  const bag = (id: string) => flag(scanned ? entryOf(inventory, id) !== null : undefined);
  const search = query.trim();
  const matches = search ? new Set(catalog.items.filter(item => matchesLivingQuery(item, search, language))) : null;
  const accepts = (item: LivingItem) => (!version || !!item.neighbor) && (!matches || matches.has(item));
  const rows = catalog.items.map(item => {
    const info = livingTags(catalog, item);
    const id = String(item.id);
    return {
      item,
      tags: {
        ...info,
        progress: progressOf(isMarked(owned, id)),
        wish: flag(wishes?.has(id)),
        bag: bag(version ? neighborVersionId(id) : id),
        way: groups?.length ? info.way?.filter(w => groups.includes(livingWayGroup(catalog.id, w))) : info.way,
      },
      gifts: handbookReactions(item, id => livingGiftReactions(catalog, item, id)),
    };
  });
  const result = browse(rows, selection, accepts, children);
  if (!result.waiting?.length) {
    countRetained(catalog, selection, rows, accepts, result);
    // 启用友邻服饰、尺码或送礼会改查友邻版的背包编号。普通款的库存不能拿来预告友邻版。
    if (clothing && !version && (selection.tags.bag || selection.tags.neighbor?.exclude.length)) {
      const outfits = rows.filter(row => row.item.neighbor).map(row => ({
        ...row, tags: { ...row.tags, bag: bag(neighborVersionId(row.item.id)) },
      }));
      const preview = browse(outfits, replaceRow(selection, 'neighbor'), accepts);
      for (const key of Object.keys(preview.counts)) {
        if (key !== 'neighbor' && key !== 'size' && !key.startsWith('gift:')) continue;
        result.counts[key] = preview.counts[key];
        result.singleCounts[key] = preview.singleCounts[key];
      }
    }
  }
  sortLiving(result.found, sortBy, owned, version);
  const sets = visibleSets(catalog, result.found, owned);
  const named = sets.filter(set => set.id !== '?');
  const setProgress = owned && named.length ? {
    total: named.length, complete: named.filter(set => set.owned === set.total).length,
  } : null;
  const missing = owned && result.found.filter(item => !owned.has(String(item.id))).length;
  return { ...result, version, sets, setProgress, missing };
}

/** 套组视图按当前结果分组，收集进度仍用整个套组。 */
function visibleSets(catalog: LivingCatalog, found: readonly LivingItem[], owned: Marked) {
  const counts = new Map<string, number>();
  for (const item of found) {
    const id = item.set || '?';
    counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  return Array.from(counts, ([id, count]) => {
    const members = id === '?' ? catalog.items.filter(item => !item.set) : catalog.sets.get(id) ?? [];
    return { id, count, total: members.length, owned: countMarked(owned, members.map(item => String(item.id))) };
  });
}
