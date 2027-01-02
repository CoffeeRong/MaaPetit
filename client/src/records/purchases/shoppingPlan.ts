import { usesVisitAllowance } from '@/catalog/shopCatalog';
import { chooseShops, MAX_SHOP_ITEMS, type ShopAvailability, type ShopStop } from './shopStops';
import { normalizeShoppingName, type ShoppingItem } from '@/records/shoppingList';

/** 只有主动设置件数的物品参与选店。查询有上限，后来加到清单的物品也先标为未查。 */
export function shoppingWants(items: readonly ShoppingItem[]) {
  return new Map(items.filter(item => item.quantity > 0).map(item => [normalizeShoppingName(item.itemName), item]));
}

export function shoppingQuery(wants: ReturnType<typeof shoppingWants>) {
  return new Map([...wants].slice(0, MAX_SHOP_ITEMS).map(([key, item]) => [key, item.itemName]));
}

export interface ShoppingOffers extends ShopAvailability {
  names: ReadonlyMap<string, string>;
}

type Reason = 'unchecked' | 'failed' | 'unsold' | 'skipped' | 'overLimit';
export interface ShoppingAllocation {
  stop?: number;
  count: number;
  missing: number;
  reason?: Reason;
}

/** 同一批在售信息可以随件数与可用额度重算。清单没有查询过的物品不占这次的额度。 */
export function shoppingPlan(wants: ReturnType<typeof shoppingWants>, search: ShoppingOffers, skipped: ReadonlySet<string>, left: number, language = 'zh-CN') {
  const counts = new Map([...wants].filter(([id]) => search.names.has(id)).map(([id, item]) => [id, item.quantity]));
  const exempt = new Set([...counts.keys()].filter(id => {
    const item = wants.get(id)!;
    return !usesVisitAllowance(item.itemName, item.catalogCategory, language);
  }));
  const { stops, failed, unsold, skippedOnly } = chooseShops(counts, search, skipped, left, exempt);
  const total = [...wants.values()].reduce((sum, item) => sum + item.quantity, 0);
  const assigned = new Map<string, { stop: number; count: number }>();
  let pieces = 0;
  stops.forEach(({ items }, i) => {
    for (const { id, count } of items) {
      assigned.set(id, { stop: i + 1, count });
      pieces += count;
    }
  });
  const rows = new Map<string, ShoppingAllocation>();
  const gaps = new Map<Reason, { name: string; count: number }[]>();
  for (const [id, item] of wants) {
    const order = assigned.get(id);
    const count = order?.count ?? 0;
    const missing = item.quantity - count;
    const reason = !missing ? undefined : !counts.has(id) ? 'unchecked' : failed.includes(id) ? 'failed'
      : unsold.includes(id) ? 'unsold' : skippedOnly.includes(id) ? 'skipped' : 'overLimit';
    rows.set(id, { ...order, count, missing, reason });
    if (reason) {
      const group = gaps.get(reason) ?? [];
      group.push({ name: item.itemName, count: missing });
      gaps.set(reason, group);
    }
  }
  const charged = [...assigned].reduce((sum, [id, line]) => sum + (exempt.has(id) ? 0 : line.count), 0);
  return { stops, rows, gaps, pieces, total, charged };
}

/** An entire stop is one operation. Never take a partial payment for a superseded plan. */
export function afterShoppingStop(before: readonly ShoppingItem[], stop: ShopStop, language = 'zh-CN') {
  const due = new Map(stop.items.map(({ id, count }) => [id, count]));
  if (!due.size || due.size !== stop.items.length) return null;
  const after: ShoppingItem[] = [];
  let pieces = 0;
  let charged = 0;
  for (const item of before) {
    const id = normalizeShoppingName(item.itemName);
    const count = due.get(id);
    if (count === undefined) { after.push(item); continue; }
    if (!Number.isSafeInteger(count) || count < 1 || count > item.quantity) return null;
    if (count < item.quantity) after.push({ ...item, quantity: item.quantity - count });
    pieces += count;
    if (usesVisitAllowance(item.itemName, item.catalogCategory, language)) charged += count;
    due.delete(id);
  }
  return due.size ? null : { after, pieces, charged };
}
