/**
 * 购物清单与愿望单「去哪几家买」：按家具和服饰的共用额度选店，其他商品仍参与选店。
 * 店里的东西不会卖完，所以想要 3 件的可以在同一家买 3 件。
 */

/** 一次最多算几种物品（下面用一个整数的每一位表示一种） */
export const MAX_SHOP_ITEMS = 30;
/** 先试这么多家以内的全部组合，还不够再逐家挑 */
const EXACT_STOPS = 3;

/** 星空码 → 这家店卖哪些想要的（物品 id） */
export type ShopOffers = ReadonlyMap<string, ReadonlySet<string>>;

export interface ShopStop {
  star: string;
  /** 在这家买什么，各买几件 */
  items: { id: string; count: number }[];
}

export interface ShopAvailability {
  offers: ShopOffers;
  failed: readonly string[];
}

/** 愿望单用编号，购物清单用规范化名称。区分无人出售、查询失败和玩家跳过的卖家。 */
export function chooseShops(wants: ReadonlyMap<string, number>, { offers, failed }: ShopAvailability,
  skipped: ReadonlySet<string>, left: number, exempt?: ReadonlySet<string>) {
  const available = new Map([...offers].filter(([star]) => !skipped.has(star)));
  const sold = new Set([...offers.values()].flatMap(ids => [...ids]));
  const remaining = new Set([...available.values()].flatMap(ids => [...ids]));
  const unknown = new Set(failed.filter(id => wants.has(id)));
  return {
    stops: planShopStops(wants, available, left, exempt),
    unsold: [...wants.keys()].filter(id => !sold.has(id) && !unknown.has(id)),
    skippedOnly: [...wants.keys()].filter(id => sold.has(id) && !remaining.has(id)),
    failed: [...unknown],
  };
}

/**
 * 尽量少跑几家，买齐有卖的不占额度商品，并用剩余额度买家具和服饰。愿望单只有后者。
 * 每种不占额度的商品按一个覆盖目标算，分配到店时再取所需的全部数量。
 */
export function planShopStops(wants: ReadonlyMap<string, number>, offers: ShopOffers, limit: number,
  exempt?: ReadonlySet<string>): ShopStop[] {
  const ids = [...wants.keys()].slice(0, MAX_SHOP_ITEMS);
  const counts = ids.map(id => Math.max(0, wants.get(id) ?? 0));
  const free = ids.map(id => exempt?.has(id) ?? false);
  const coverage = (mask: number) => {
    let limited = 0;
    let other = 0;
    for (let bit = 0; bit < ids.length; bit++) {
      if (!(mask & (1 << bit))) continue;
      if (free[bit]) other++;
      else limited += counts[bit];
    }
    return other + Math.min(limited, limit);
  };

  // 卖的东西一样的店只留第一家；别家全都有的店不用看
  const stars = new Map<number, string>();
  for (const [star, sold] of offers) {
    const mask = ids.reduce((bits, id, bit) => (counts[bit] && (limit > 0 || free[bit]) && sold.has(id) ? bits | (1 << bit) : bits), 0);
    if (mask && !stars.has(mask)) stars.set(mask, star);
  }
  const shops = [...stars.keys()]
    .filter((mask, _, all) => !all.some((other) => other !== mask && (other & mask) === mask))
    .sort((a, b) => coverage(b) - coverage(a));
  const goal = coverage(shops.reduce((bits, mask) => bits | mask, 0));
  if (!goal) return [];

  const best = coverage(shops[0]);
  const combine = (from: number, bits: number, left: number): number[] | null => {
    if (coverage(bits) >= goal) return [];
    if (!left || coverage(bits) + best * left < goal) return null;
    for (let index = from; index < shops.length; index++) {
      const rest = combine(index + 1, bits | shops[index], left - 1);
      if (rest) return [shops[index], ...rest];
    }
    return null;
  };
  let chosen: number[] | null = null;
  for (let stops = 1; stops <= EXACT_STOPS && !chosen; stops++) chosen = combine(0, 0, stops);
  if (!chosen) {
    chosen = [];
    for (let bits = 0; coverage(bits) < goal;) {
      const next = shops.reduce((a, b) => (coverage(bits | b) > coverage(bits | a) ? b : a));
      chosen.push(next);
      bits |= next;
    }
  }

  let left = limit;
  let bought = 0;
  return chosen.map((mask) => {
    const items: ShopStop['items'] = [];
    ids.forEach((id, bit) => {
      if (!(mask & (1 << bit)) || bought & (1 << bit)) return;
      const count = free[bit] ? counts[bit] : Math.min(counts[bit], left);
      if (!count) return;
      items.push({ id, count });
      if (!free[bit]) left -= count;
      bought |= 1 << bit;
    });
    return { star: stars.get(mask)!, items };
  }).filter(stop => stop.items.length);
}
