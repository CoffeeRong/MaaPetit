/** 愿望单里记什么，和照着它算的：按怎么获得分组，合计材料和价钱 */
import { LIVING_CHANNELS, UNKNOWN_WAY, fromTvBox, livingSourceGroups, type LivingCatalog, type LivingItem } from '@/catalog/livingCatalog';

export interface Wish {
  /** 想要几件，1～999 */
  count: number;
  /** 又能自己做、又能在格连商店买的，走哪边；不写是自己做 */
  way?: 'craft' | 'glenn';
}

/** 物品编号 → 想要几件 */
export type Wishes = Readonly<Record<string, Wish>>;
/** 逐件修改，null 是移出清单；别处同时改的其他物品不受影响 */
export type WishChanges = Readonly<Record<string, Wish | null>>;

export const MAX_WISH_COUNT = 999;
/** 资料里碎钱的叫法 */
export const COINS = '碎钱';

export type WishSection = 'craft' | 'glenn' | 'other';

export interface WishRow {
  id: string;
  item: LivingItem;
  count: number;
}

export function withWishChanges(wishes: Wishes, changes: WishChanges): Wishes {
  const next: Record<string, Wish> = { ...wishes };
  for (const [id, change] of Object.entries(changes)) {
    if (change) next[id] = change;
    else delete next[id];
  }
  return next;
}

/** 又能自己做、又能在格连商店买，由用户选走哪边 */
export const hasTwoWays = (item: LivingItem) => item.craft !== undefined && item.glenn !== undefined;

export function wishSection(item: LivingItem, wish: Wish): WishSection {
  if (hasTwoWays(item)) return wish.way ?? 'craft';
  if (item.craft) return 'craft';
  return item.glenn !== undefined ? 'glenn' : 'other';
}

/** 这份图鉴里想要的物品，按怎么获得分三段，段内按图鉴的顺序；不在这份资料里的不算 */
export function groupWishes(catalog: LivingCatalog, wishes: Wishes): Record<WishSection, WishRow[]> {
  const groups: Record<WishSection, WishRow[]> = { craft: [], glenn: [], other: [] };
  for (const item of catalog.items) {
    const id = String(item.id);
    const wish = wishes[id];
    if (wish) groups[wishSection(item, wish)].push({ id, item, count: wish.count });
  }
  return groups;
}

/** 自己做的那些一共要哪些材料（中文名），多的在前 */
export function wishMaterials(catalog: LivingCatalog, rows: readonly WishRow[]): { name: string; count: number }[] {
  const totals = new Map<string, number>();
  for (const { item, count } of rows) {
    for (const [material, each] of Object.entries(item.craft ?? {})) {
      const name = catalog.materialName(material);
      totals.set(name, (totals.get(name) ?? 0) + each * count);
    }
  }
  return [...totals].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
}

type WishGroups = Record<WishSection, WishRow[]>;
export interface WishPrice { currency: string; amount: number }

export function wishPrice(section: WishSection, { item, count }: WishRow): WishPrice | null {
  if (section === 'craft' || (section === 'other' && fromTvBox(item))) return null;
  const currency = section === 'glenn' ? COINS : item.currency;
  const each = section === 'glenn' ? item.glenn : item.price;
  return currency && each !== undefined ? { currency, amount: each * count } : null;
}

// 每个来源各算各的，即使两个商店都收碎钱也不合并。
function wishCost(section: WishSection, rows: readonly WishRow[]) {
  const totals = new Map<string, number>();
  let unpriced = 0;
  for (const row of rows) {
    const price = wishPrice(section, row);
    if (price) totals.set(price.currency, (totals.get(price.currency) ?? 0) + price.amount);
    else if (section !== 'craft') unpriced += row.count;
  }
  return { subtotals: [...totals].map(([currency, amount]) => ({ currency, amount })), unpriced };
}

export function wishPrices(section: WishSection, rows: readonly WishRow[]): WishPrice[] {
  return wishCost(section, rows).subtotals;
}

interface WishGroup {
  section: WishSection;
  source: string;
  rows: WishRow[];
  subtotals: WishPrice[];
  unpriced: number;
}

export function wishGroups(catalog: LivingCatalog, groups: WishGroups): WishGroup[] {
  const sourceOf = livingSourceGroups(catalog);
  const bySource = new Map<string, WishRow[]>();
  for (const row of groups.other) {
    const source = sourceOf(row.item);
    if (!bySource.has(source)) bySource.set(source, []);
    bySource.get(source)!.push(row);
  }
  const result: WishGroup[] = [];
  const add = (section: WishSection, source: string, rows: WishRow[]) => {
    if (rows.length) result.push({ section, source, rows, ...wishCost(section, rows) });
  };
  add('craft', 'craft', groups.craft);
  add('glenn', 'glenn', groups.glenn);
  for (const source of LIVING_CHANNELS) {
    add('other', source, bySource.get(source) ?? []);
    bySource.delete(source);
  }
  for (const [source, rows] of bySource) {
    if (source !== 'other' && source !== UNKNOWN_WAY) add('other', source, rows);
  }
  add('other', 'other', bySource.get('other') ?? []);
  add('other', UNKNOWN_WAY, bySource.get(UNKNOWN_WAY) ?? []);
  return result;
}
