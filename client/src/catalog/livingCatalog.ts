/**
 * 家具图鉴和服饰图鉴共用的资料读取和名字翻译。列出哪些、怎么排在 `records/living/handbook.ts`。
 *
 * 资料由 scripts/sync_living_catalog.py 生成（furniture.json、clothing.json），里面的分类、颜色、套组、
 * 来源都是中文，其他语言的说法在 locales/living.json。两边各自的入口见 furnitureCatalog.ts、
 * clothingCatalog.ts：分开是为了各页只加载自己的资料，以后各自的功能也加在自己那边。
 */
import { livingLabel } from '@/i18n/catalogLabels';
import { gameItemName } from './itemNames';
import { localizedPackName } from './gameNames';
import { getMaterialById } from './materialPrices';

export type LivingCatalogId = 'furniture' | 'clothing';

export interface LivingItem {
  id: number;
  name: string;
  kind: string;
  /** 更细的种类，例如「单人床」；只有家具有 */
  sub?: string;
  /** 1 普通、2 优质、3 珍稀、4 特等、5 奇迹 */
  quality: number;
  /** 占地，宽 × 深（格） */
  size?: number[];
  colors?: string[];
  materials?: string[];
  styles?: string[];
  set?: string;
  dye?: boolean;
  /** 卖给商店的价格（碎钱） */
  sell?: number;
  /** 格连商店的价格（碎钱） */
  glenn?: number;
  /** 别处的价格，货币见 currency */
  price?: number;
  currency?: string;
  /** 制作材料：材料 id（还没有编号的新材料用名字）→ 个数 */
  craft?: Record<string, number>;
  sources?: string[];
  /** 有友邻版：同名的另一样东西，编号大 1100000。只有友邻版能送给友邻 */
  neighbor?: boolean;
  /** 友邻版在自己店里的友邻衣橱卖多少友邻服饰币；资料里没写的没有这一项 */
  neighborPrice?: number;
}

export interface LivingCatalogData {
  kinds: Record<string, { name: string; group?: string }>;
  sets: string[];
  materials?: Record<string, string>;
  items: LivingItem[];
}

/** 一组分类：家具按资料里的大类，服饰按 clothingCatalog.ts 里定的 */
export interface LivingGroup {
  id: string;
  kinds: readonly string[];
}

export interface LivingCatalog {
  /** 收集标记的记录里也这样叫（`records/marks/handbookMarks.ts`） */
  id: LivingCatalogId;
  items: readonly LivingItem[];
  byId: ReadonlyMap<string, LivingItem>;
  ids: ReadonlySet<string>;
  groups: readonly LivingGroup[];
  kindName: (kind: string) => string;
  /** 有物品的套组，按资料里的顺序 */
  sets: ReadonlyMap<string, readonly LivingItem[]>;
  /** 材料在游戏里的中文名（材料价格表里的），那里没有的用资料里的 */
  materialName: (material: string) => string;
}

/** 怎么获得：自己做、格连商店，其余是资料里的来源原文；都没有时是「来源未知」 */
export const CRAFT_WAY = 'craft';
export const GLENN_WAY = 'glenn';
export const TV_BOX = '络米电视购盲盒';
export const TV_BOX_PRICE = 3000;

/** 礼盒标价只说明抽一次的费用，不能作为指定款的单价。 */
export function fromTvBox(item: LivingItem): boolean {
  return item.sources?.includes(TV_BOX) ?? false;
}
export const UNKNOWN_WAY = 'unknown';

export function livingWays(item: LivingItem): string[] {
  const ways = [
    ...(item.craft ? [CRAFT_WAY] : []),
    ...(item.glenn !== undefined ? [GLENN_WAY] : []),
    ...(item.sources ?? []),
  ];
  return ways.length ? ways : [UNKNOWN_WAY];
}

export const LIVING_CHANNELS = ['络米电视购', '星海唤舟', '星空街市'] as const;

/** 只按图鉴确定制作、格连商店以外的来源。多个来源按首项归类，常用渠道、标价的商店和来源未知各自单列。 */
export function livingSourceGroups(catalog: LivingCatalog) {
  const channel = (item: LivingItem) => {
    const [first] = livingWays(item);
    return LIVING_CHANNELS.find(name => first.startsWith(name)) ?? first;
  };
  const items = catalog.items.filter(item => !item.craft && item.glenn === undefined);
  const separate = new Set<string>([...LIVING_CHANNELS, UNKNOWN_WAY]);
  for (const item of items) {
    if (item.currency && item.price !== undefined) separate.add(channel(item));
  }
  for (const [source, count] of countLiving(items, item => [channel(item)])) {
    if (count >= 5) separate.add(source);
  }
  return (item: LivingItem) => {
    const source = channel(item);
    return separate.has(source) ? source : 'other';
  };
}

/** 玩家整理、还没经官方核实的创想礼盒来源：名字就是游戏里的礼盒名，可以拿去聚合站搜 */
const GIFT_BOX_WAY = /^(?:塔法|禾夏)创想礼盒·[一二三]$/;

export function isGiftBoxWay(way: string): boolean {
  return GIFT_BOX_WAY.test(way);
}

export function createLivingCatalog(id: LivingCatalogId, data: LivingCatalogData, groups: readonly LivingGroup[]): LivingCatalog {
  // 默认顺序：先按大类（和页面上的大类按钮一致），同一类里按游戏的编号
  const groupOrder = new Map(groups.flatMap((group, index) => group.kinds.map((kind) => [kind, index] as const)));
  const items = [...data.items].sort((a, b) =>
    (groupOrder.get(a.kind) ?? groups.length) - (groupOrder.get(b.kind) ?? groups.length) || a.id - b.id);
  const byId = new Map(items.map((item) => [String(item.id), item]));
  const sets = new Map<string, LivingItem[]>(data.sets.map((name) => [name, []]));
  for (const item of items) if (item.set) sets.get(item.set)?.push(item);
  for (const [name, items] of sets) if (!items.length) sets.delete(name);
  return {
    id,
    items,
    byId,
    ids: new Set(byId.keys()),
    groups,
    kindName: (kind) => data.kinds[kind]?.name ?? kind,
    sets,
    materialName: (material) => getMaterialById(Number(material))?.name ?? data.materials?.[material] ?? material,
  };
}

export { livingLabel };

/** 物品名：少数没有市场译名的（工具外观、肤色）在标签包里 */
export function livingItemName(item: Pick<LivingItem, 'name'>, language: string): string {
  const label = livingLabel(item.name, language);
  return label !== item.name ? label : gameItemName(item.name, language);
}

export function livingMaterialName(name: string, language: string): string {
  return localizedPackName(name, language) ?? gameItemName(name, language);
}

/** 下拉框里的选项：这一批物品里出现过的值和件数，按件数从多到少 */
export function countLiving(items: readonly LivingItem[], valuesOf: (item: LivingItem) => readonly string[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const item of items) for (const value of valuesOf(item)) counts.set(value, (counts.get(value) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1]);
}
