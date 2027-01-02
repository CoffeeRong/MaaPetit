/** 愿望单「去哪几家买」：点了才查今天谁的店在卖想要的，挑出跑得最少的几家。在一家买好了，从愿望单里减掉，今天还能买的也减掉 */
import { create } from 'zustand';
import type { LivingItem } from '@/catalog/livingCatalog';
import { countPurchases } from '@/records/purchases/store';
import { chooseShops, MAX_SHOP_ITEMS, type ShopStop } from '@/records/purchases';
import { groupWishes, wishSection, type Wishes } from '@/records/wishlist';
import { useWishlistStore } from '@/records/wishlist/store';
import { offersToday, shopDay, type OffersToday } from '@/services/shopOffersService';

export interface ShopSearch extends OffersToday {
  /** 查过的物品，按图鉴的顺序 */
  items: ReadonlyMap<string, LivingItem>;
}

interface WishShops {
  /** 正在查第几件，一共几件；没在查时为 null */
  progress: { done: number; total: number } | null;
  search: ShopSearch | null;
  /** 点过「换一家」的 */
  skipped: ReadonlySet<string>;
}

export const useWishShops = create<WishShops>(() => ({ progress: null, search: null, skipped: new Set() }));

export function skipShop(star: string): void {
  useWishShops.setState(({ skipped }) => ({ skipped: new Set([...skipped, star]) }));
}

export interface ShopsToday {
  /** 去哪几家，在每家买什么 */
  stops: ShopStop[];
  /** 今天没有人卖的 */
  unsold: string[];
  /** 网络出错没查成的 */
  failed: string[];
}

/**
 * 今天去哪几家：查过的里面现在还想去店里买的（又能自己做的，可能已经改成自己做了），去掉点过「换一家」的店，在还能买的 `left` 件里跑得最少。
 * 没有人卖、没查成的也只说还想买的
 */
export function shopsToday({ items, offers, failed }: ShopSearch, skipped: ReadonlySet<string>, wishes: Wishes, left: number): ShopsToday {
  const wants = new Map([...items].flatMap(([id, item]) => {
    const wish = wishes[id];
    return wish && wishSection(item, wish) === 'glenn' ? [[id, wish.count] as const] : [];
  }));
  const selected = chooseShops(wants, { offers, failed }, skipped, left);
  return { stops: selected.stops, unsold: selected.unsold, failed: selected.failed };
}

/** 在一家买好了：从愿望单里减掉，今天还能买的也减掉。再叫一次，再减一次；愿望单没存下时，今天买过的照样算 */
export function markBought(items: readonly { id: string; count: number }[]): void {
  const { record, change } = useWishlistStore.getState();
  const changes = items.flatMap(({ id, count }) => {
    const wish = record?.wishes[id];
    return wish ? [[id, wish.count > count ? { ...wish, count: wish.count - count } : null] as const] : [];
  });
  countPurchases(shopDay(), items.reduce((sum, { count }) => sum + count, 0));
  if (changes.length) void change(Object.fromEntries(changes));
}

/** 愿望单里要去格连商店买的，家具和服饰一起 */
async function shopWishes(): Promise<Map<string, LivingItem>> {
  const [{ furnitureCatalog }, { clothingCatalog }] = await Promise.all([
    import('@/catalog/furnitureCatalog'), import('@/catalog/clothingCatalog'),
  ]);
  const { record } = useWishlistStore.getState();
  return new Map([furnitureCatalog, clothingCatalog]
    .flatMap((catalog) => (record ? groupWishes(catalog, record.wishes).glenn : []))
    .map(({ id, item }) => [id, item]));
}

let running = false;

export async function findShops(): Promise<void> {
  if (running) return;
  running = true;
  try {
    const items = new Map([...await shopWishes()].slice(0, MAX_SHOP_ITEMS));
    const total = items.size;
    useWishShops.setState({ progress: { done: 0, total }, skipped: new Set() });
    const names = new Map([...items].map(([id, { name }]) => [id, name]));
    const found = await offersToday(names, (done) => useWishShops.setState({ progress: { done, total } }));
    useWishShops.setState({ search: { ...found, items } });
  } finally {
    running = false;
    useWishShops.setState({ progress: null });
  }
}
