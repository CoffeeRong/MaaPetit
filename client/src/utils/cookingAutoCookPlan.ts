/**
 * 工作台「自动做菜」页签的做菜方案。
 *
 * 方案只保存在本机，只在这个页签发起自动做菜时传给智能体；自动流里的
 * 「自动做菜（重构版）」用任务自己的选项，两边互不读取。两边用同一组编辑组件和
 * 下面这些增删改函数，交给智能体的清单和保留数量形状也相同（见 cookingPlanOption.ts）。
 */
import type { CuisineInventory } from '@/services/cuisineRecordService';
import { cookingDetails, cookingItems } from '@/utils/handbookCooking';
import { CUISINE_RECIPES, type CuisineRecipe, type DishCategoryId } from '@/utils/cuisineRecipes';
import type { RecipeStatusInfo } from '@/utils/cuisineRecipeStatus';
import { starSlots } from '@/utils/cuisineInventory';
import { readPlanOption, readReserveOption } from '@/utils/cookingPlanOption';

export type AutoCookQuality = 'white' | 'blue' | 'purple' | 'gold';
/** 指定食材最高用到几星；3 表示不限 */
export type AutoCookStars = 1 | 2 | 3;
/** 这道菜的目标：照常做，或先到自由烹饪做一份来探索（游戏还没学会的菜） */
export type AutoCookTarget = 'cook' | 'unlock';
/** 保留数量按星级填：有星级的食材 1～3，没有星级的食材只有一级，用 0（NO_STAR_LEVEL） */
export type ReserveLevel = 0 | 1 | 2 | 3;
export type ReserveLevelKey = '0' | '1' | '2' | '3';

/**
 * 一种食材的保留数量（交给智能体的格式，见 cookingPlanOption.ts）：
 * - stars：指定了这种食材的槽位只用这几个星级；没有这一项时按全局的「默认可用星级」。没有星级的食材不设。
 * - keep：每个星级做完后至少留几个，键是星级（"1"～"3"，没有星级的食材用 "0"），缺的星级按 0。
 */
export interface ReserveEntry {
  stars?: AutoCookStars[];
  keep: Partial<Record<ReserveLevelKey, number>>;
}

/**
 * 保留数量的一项：按星级填的 ReserveEntry，或旧格式的一个数（所有星级合计）。
 * 旧格式只为读作者本机已经存的设置：智能体照旧按合计遵守，编辑器标成「旧格式」，一改就换成按星级填。
 */
export type ReserveValue = ReserveEntry | number;

/**
 * 一格用什么食材：null 用默认的（游戏自动放，或自动选最便宜的）；一种写材料 id；几种写 id 数组，
 * 智能体每轮只用其中一种，用完换下一种（先品质低的，再库存多的）。
 */
export type SlotMaterials = string | string[] | null;

export interface AutoCookPlanEntry {
  recipe: string;
  /** 这道菜做几份；智能体按每轮最多 5 份分轮，最后一轮调成剩下的份数。0 表示做到食材用完 */
  portions: number;
  /** 每个槽位指定的食材，见 SlotMaterials */
  materials: SlotMaterials[];
  /** 'unlock' 只用在「自动探索」的清单：先探索，0 份；自动做菜只做学会了的菜，都是 'cook' */
  target?: AutoCookTarget;
}

export interface AutoCookPlan {
  entries: AutoCookPlanEntry[];
  maxQuality: AutoCookQuality;
  maxStars: AutoCookStars;
  /**
   * 每种食材的保留数量（材料 id → 按星级的保留和星级范围，见 ReserveEntry）。
   * 智能体只在指定了这种食材的槽位遵守；都是 0 也不设星级范围时不起作用，留在列表里方便再改
   */
  reserve: Record<string, ReserveValue>;
  stopWhenFull: boolean;
}

/** 算可用库存时的范围：品质上限、星级上限和每种食材的保留数量 */
export interface StockLimits {
  maxQuality?: AutoCookQuality;
  maxStars?: AutoCookStars;
  reserve?: Readonly<Record<string, ReserveValue>>;
}

export const AUTO_COOK_PLAN_KEY = 'maapetit-cooking-autocook-plan-v1';
/** 工作台「自动探索」页签的方案（只放先探索的菜，0 份），和「自动做菜」分开保存 */
export const AUTO_EXPLORE_PLAN_KEY = 'maapetit-cooking-explore-plan-v1';
export const AUTO_COOK_QUALITIES: readonly AutoCookQuality[] = ['white', 'blue', 'purple', 'gold'];
export const AUTO_COOK_STARS: readonly AutoCookStars[] = [1, 2, 3];
export const AUTO_COOK_MAX_DISHES = 30;
export const AUTO_COOK_MAX_PORTIONS = 999;
export const AUTO_COOK_MAX_RESERVE = 999;
/** 没有星级的材料（库存记录里只有一个数）在保留数量里用的星级键 */
export const NO_STAR_LEVEL = 0;
/**
 * 自动做菜能做的分类：菜谱列表四个页签的菜在灶台做；自由烹饪专属的菜（什锦类）智能体在自由烹饪里一次做一份。
 * 奇迹盛宴、神秘料理不在列表里，也不能在自由烹饪里做。
 */
export const AUTO_COOK_CATEGORIES: readonly DishCategoryId[] = ['simple', 'signature', 'banquet', 'secret', 'free'];
/** 一轮最多做的份数（烹饪界面份数条的上限） */
export const PORTIONS_PER_ROUND = 5;

export const DEFAULT_AUTO_COOK_PLAN: AutoCookPlan = {
  entries: [],
  maxQuality: 'blue',
  maxStars: 3,
  reserve: {},
  stopWhenFull: false,
};

/** 「自动探索」页签的默认：探索每道菜只做一份，食材品质默认放宽到金色及以下 */
export const DEFAULT_EXPLORE_PLAN: AutoCookPlan = { ...DEFAULT_AUTO_COOK_PLAN, maxQuality: 'gold' };

const recipeById = new Map(CUISINE_RECIPES.map((recipe) => [recipe.id, recipe]));
const QUALITY_RANK: Record<AutoCookQuality, number> = { white: 0, blue: 1, purple: 2, gold: 3 };

/** 一种食材所有星级合计的库存 */
export function totalStock(inventory: CuisineInventory | null, id: string): number {
  return (inventory?.items[id] ?? []).reduce((sum, count) => sum + count, 0);
}

/** 这种食材保留数量的星级：有星级的 1、2、3，没有星级的只有 0 */
export function reserveLevels(id: string): ReserveLevel[] {
  return starSlots(id) === 3 ? [1, 2, 3] : [NO_STAR_LEVEL];
}

/**
 * 一种食材在库存记录里的星级和每级的数量（只算扫描读到的）：记录按 1★、2★、3★ 存三个数，
 * 没有星级的食材只有一个数，算作星级 0；记录里没有这种食材时按它有的星级，都是 0。
 */
function levelCounts(inventory: CuisineInventory | null, id: string): [ReserveLevel, number][] {
  const counts = inventory?.items[id] ?? [];
  if (counts.length === 3) return counts.map((count, index) => [(index + 1) as ReserveLevel, count]);
  if (counts.length) return [[NO_STAR_LEVEL, counts.reduce((sum, count) => sum + count, 0)]];
  return reserveLevels(id).map((level) => [level, 0]);
}

/** 这个星级能不能用：没有星级的总能用；有星级的按这种食材自己的星级范围，没设时按全局上限 */
function levelAllowed(level: ReserveLevel, value: ReserveValue | undefined, maxStars: AutoCookStars = 3): boolean {
  if (level === NO_STAR_LEVEL) return true;
  const own = value !== undefined && !isLegacyReserve(value) ? value.stars : undefined;
  return own?.length ? own.includes(level) : level <= maxStars;
}

export function isLegacyReserve(value: ReserveValue | undefined): value is number {
  return typeof value === 'number';
}

/** 这一项有没有要遵守的：旧格式大于 0，或设了星级范围、某个星级要留 */
export function reserveActive(value: ReserveValue | undefined): boolean {
  if (value === undefined) return false;
  if (isLegacyReserve(value)) return value > 0;
  return Boolean(value.stars?.length) || Object.values(value.keep).some((count) => (count ?? 0) > 0);
}

/** 指定了这种食材的槽位能用的星级：它自己的星级范围，没设时按全局上限；没有星级的食材只有 0 */
export function reserveStars(id: string, value: ReserveValue | undefined, maxStars: AutoCookStars = 3): ReserveLevel[] {
  return reserveLevels(id).filter((level) => levelAllowed(level, value, maxStars));
}

/** 一个星级的库存、保留和还能用的 */
export interface ReserveLevelStock {
  level: ReserveLevel;
  have: number;
  keep: number;
  /** 在这种食材能用的星级里 */
  allowed: boolean;
  /** max(0, 库存 − 保留)，不在星级范围里为 0 */
  usable: number;
  /** 能用的星级里，保留比库存多；不在星级范围里的一个都不用，留多少都不算 */
  over: boolean;
}

/** 编辑器一行要显示的：每个星级的情况、还能用几个、品质是否超出范围 */
export interface ReserveStock {
  levels: ReserveLevelStock[];
  usable: number;
  /** 品质高于「食材品质范围」：指定了它的槽位一个都用不了 */
  qualityOut: boolean;
}

/**
 * 按库存记录算一种食材还能用几个（和智能体的规则一致）：能用的星级里，每个星级取「库存 − 保留」和 0 中较大的，
 * 再加起来；品质超出范围时是 0。旧格式按原规则：不超过「所有星级合计 − 保留数量」。
 * 只算扫描读到的数量，宁可少估；没有库存记录时返回 null，不估算。
 */
export function reserveStock(
  inventory: CuisineInventory | null,
  id: string,
  value: ReserveValue | undefined,
  limits: Pick<StockLimits, 'maxQuality' | 'maxStars'> = {},
): ReserveStock | null {
  if (!inventory) return null;
  const quality = cookingItems[id]?.quality;
  const qualityOut = limits.maxQuality !== undefined && quality !== undefined && quality > QUALITY_RANK[limits.maxQuality];
  const legacy = isLegacyReserve(value) ? value : 0;
  const levels = levelCounts(inventory, id).map(([level, have]): ReserveLevelStock => {
    const keep = value !== undefined && !isLegacyReserve(value) ? (value.keep[String(level) as ReserveLevelKey] ?? 0) : 0;
    const inside = levelAllowed(level, value, limits.maxStars);
    return { level, have, keep, allowed: inside, usable: inside ? Math.max(0, have - keep) : 0, over: inside && keep > have };
  });
  let usable = levels.reduce((sum, level) => sum + level.usable, 0);
  if (legacy > 0) usable = Math.max(0, Math.min(usable, levels.reduce((sum, level) => sum + level.have, 0) - legacy));
  return { levels, usable: qualityOut ? 0 : usable, qualityOut };
}

/**
 * 范围内能用的库存：品质高于上限的食材不算；有星级的食材只算能用的星级
 * （库存记录按 1★、2★、3★ 存三个数，没有星级的食材只有一个数）。
 * 只算扫描读到的数量：没读全的格子、不在这次覆盖范围内沿用的旧数量都不算，宁可少估。
 * 设了保留数量时按 reserveStock 的规则扣掉：每个星级不碰保留线（旧格式按所有星级合计）。
 */
export function usableStock(inventory: CuisineInventory | null, id: string, limits: StockLimits = {}): number {
  return reserveStock(inventory, id, limits.reserve?.[id], limits)?.usable ?? 0;
}

export function plannable(recipe: CuisineRecipe): boolean {
  return AUTO_COOK_CATEGORIES.includes(recipe.category);
}

/** 「自动探索」的分类和自动做菜一样：自由烹饪专属的菜不在菜谱列表里，智能体直接到自由烹饪试做 */
export const EXPLORE_CATEGORIES: readonly DishCategoryId[] = AUTO_COOK_CATEGORIES;

export function explorePlannable(recipe: CuisineRecipe): boolean {
  return EXPLORE_CATEGORIES.includes(recipe.category);
}

export function clampPortions(value: unknown): number {
  const portions = Math.trunc(Number(value));
  return Number.isFinite(portions) ? Math.min(AUTO_COOK_MAX_PORTIONS, Math.max(0, portions)) : PORTIONS_PER_ROUND;
}

/** 份数分成几轮（每轮最多 5 份）；0 份（做到用完）返回 null */
export function roundsFor(portions: number): number | null {
  return portions > 0 ? Math.ceil(portions / PORTIONS_PER_ROUND) : null;
}

/** 这道菜的份数分成几轮：自由烹饪专属的菜没有数量条，一次做一份 */
export function recipeRounds(recipe: CuisineRecipe, portions: number): number | null {
  if (recipe.category !== 'free') return roundsFor(portions);
  return portions > 0 ? portions : null;
}

/** 一格选了哪些食材（没选是空的） */
export function chosenMaterials(value: SlotMaterials | undefined): string[] {
  return value === null || value === undefined ? [] : [value].flat();
}

/** 选的食材按 SlotMaterials 的写法存：没有是 null，一种只写 id（和以前一样），几种写数组 */
export function slotMaterials(ids: readonly string[]): SlotMaterials {
  const unique = [...new Set(ids)];
  return unique.length === 0 ? null : unique.length === 1 ? unique[0] : unique;
}

/** 某道菜每个槽位可选的食材（材料 id），来自图鉴的槽位资料 */
export function slotCandidates(recipe: CuisineRecipe): string[][] {
  return (cookingDetails[recipe.name]?.slotItems ?? []).map((slot) => [...new Set(slot)]);
}

/**
 * 指定了食材的菜要做的份数超过可用库存（`stockOf`，范围内、扣掉保留数量后）时，列出不够的食材
 * （同一种食材用在两格要两倍）。智能体开始做这道菜时会按游戏里的实际库存拒绝；
 * 份数填 0 时做到指定食材用完，不算不够。
 * 选了几种的格子按这几种的合计算；几格选的有重叠时，要合起来也够（和 estimateServings 同一个道理），
 * 只报格数最少的那一组。已经单独报了不够的一种食材，和不用它的格子合起来当然也不够，不再报一次。
 */
export function materialShortages(
  entry: AutoCookPlanEntry,
  stockOf: (id: string) => number,
): { ids: string[]; have: number; need: number }[] {
  if (entry.portions <= 0) return [];
  const slots = entry.materials.map(chosenMaterials).filter((ids) => ids.length > 0);
  const uses = new Map<string, number>();
  for (const ids of slots) if (ids.length === 1) uses.set(ids[0], (uses.get(ids[0]) ?? 0) + 1);
  const short = [...uses]
    .map(([id, count]) => ({ ids: [id], have: stockOf(id), need: entry.portions * count }))
    .filter(({ have, need }) => have < need);
  const groups = Array.from({ length: (1 << slots.length) - 1 }, (_, index) => slots.filter((_ids, slot) => (index + 1) & (1 << slot)))
    .filter((group) => group.some((ids) => ids.length > 1))
    .filter((group) => !short.some(({ ids: [id] }) => group.every((ids) => !ids.includes(id) || ids.length === 1) && group.flat().includes(id)))
    .sort((a, b) => a.length - b.length);
  for (const group of groups) {
    const ids = [...new Set(group.flat())];
    const have = ids.reduce((sum, id) => sum + stockOf(id), 0);
    const need = entry.portions * group.length;
    if (have < need) return [...short, { ids, have, need }];
  }
  return short;
}

function clampReserve(raw: unknown): number | null {
  // 只认数字和数字字符串：null、false、""、[] 不当作 0，true 不当作 1
  if (typeof raw !== 'number' && (typeof raw !== 'string' || raw.trim() === '')) return null;
  const count = Math.trunc(Number(raw));
  return Number.isFinite(count) ? Math.min(AUTO_COOK_MAX_RESERVE, Math.max(0, count)) : null;
}

/** 一种食材按星级的保留：只留它有的星级，个数取 0 到 999 的整数；星级范围只留 1～3，空的去掉（按全局） */
export function sanitizeReserveEntry(id: string, value: unknown): ReserveEntry {
  const raw = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
  const levels = reserveLevels(id);
  const keep: ReserveEntry['keep'] = {};
  const counts = raw.keep && typeof raw.keep === 'object' && !Array.isArray(raw.keep) ? (raw.keep as Record<string, unknown>) : {};
  for (const level of levels) {
    const count = clampReserve(counts[String(level)]);
    if (count !== null && counts[String(level)] !== undefined) keep[String(level) as ReserveLevelKey] = count;
  }
  const stars = Array.isArray(raw.stars) && levels[0] !== NO_STAR_LEVEL
    ? AUTO_COOK_STARS.filter((level) => (raw.stars as unknown[]).includes(level))
    : [];
  return stars.length ? { stars, keep } : { keep };
}

/** 保留数量：只留认识的食材；旧格式的一个数保留原样（取 0 到 999 的整数），其余按 sanitizeReserveEntry */
export function sanitizeReserve(value: unknown): Record<string, ReserveValue> {
  const reserve: Record<string, ReserveValue> = {};
  if (!value || typeof value !== 'object' || Array.isArray(value)) return reserve;
  for (const [id, raw] of Object.entries(value as Record<string, unknown>)) {
    if (!cookingItems[id]) continue;
    if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
      reserve[id] = sanitizeReserveEntry(id, raw);
      continue;
    }
    const count = clampReserve(raw);
    if (count !== null) reserve[id] = count;
  }
  return reserve;
}

function sanitizeMaterials(recipe: CuisineRecipe, value: unknown): SlotMaterials[] {
  const slots = slotCandidates(recipe);
  const raw = Array.isArray(value) ? value : [];
  return slots.map((candidates, index) =>
    slotMaterials([raw[index]].flat().filter((id): id is string => typeof id === 'string' && candidates.includes(id))));
}

/** 校验从本机读回或外部传入的方案：去掉不认识或找不到的菜、重复的菜和越界的轮数 */
export function sanitizePlan(
  value: unknown,
  accept: (recipe: CuisineRecipe) => boolean = plannable,
  defaults: AutoCookPlan = DEFAULT_AUTO_COOK_PLAN,
): AutoCookPlan {
  if (!value || typeof value !== 'object') return { ...defaults, entries: [] };
  const raw = value as Partial<Record<keyof AutoCookPlan, unknown>>;
  const entries: AutoCookPlanEntry[] = [];
  for (const item of Array.isArray(raw.entries) ? raw.entries : []) {
    if (!item || typeof item !== 'object') continue;
    const fields = item as { recipe?: unknown; portions?: unknown; rounds?: unknown; materials?: unknown; target?: unknown };
    if (typeof fields.recipe !== 'string') continue;
    const found = recipeById.get(fields.recipe);
    if (!found || !accept(found) || entries.some((entry) => entry.recipe === fields.recipe)) continue;
    // 早期开发版按轮保存，换算成份数（每轮 5 份）
    const portions = fields.portions !== undefined ? fields.portions : Number(fields.rounds ?? 1) * PORTIONS_PER_ROUND;
    entries.push({
      recipe: fields.recipe,
      portions: clampPortions(portions),
      materials: sanitizeMaterials(found, fields.materials),
      target: fields.target === 'unlock' ? 'unlock' : 'cook',
    });
    if (entries.length >= AUTO_COOK_MAX_DISHES) break;
  }
  const maxQuality = AUTO_COOK_QUALITIES.includes(raw.maxQuality as AutoCookQuality)
    ? (raw.maxQuality as AutoCookQuality)
    : defaults.maxQuality;
  const maxStars = AUTO_COOK_STARS.includes(raw.maxStars as AutoCookStars)
    ? (raw.maxStars as AutoCookStars)
    : defaults.maxStars;
  return { entries, maxQuality, maxStars, reserve: sanitizeReserve(raw.reserve), stopWhenFull: raw.stopWhenFull === true };
}

export function loadAutoCookPlan(
  key: string = AUTO_COOK_PLAN_KEY,
  accept: (recipe: CuisineRecipe) => boolean = plannable,
  defaults: AutoCookPlan = DEFAULT_AUTO_COOK_PLAN,
): AutoCookPlan {
  try {
    const text = localStorage.getItem(key);
    return sanitizePlan(text ? JSON.parse(text) : null, accept, defaults);
  } catch {
    return sanitizePlan(null, accept, defaults);
  }
}

export function saveAutoCookPlan(plan: AutoCookPlan, key: string = AUTO_COOK_PLAN_KEY): void {
  try {
    localStorage.setItem(key, JSON.stringify(plan));
  } catch {
    // 本机存储不可用时只在这次打开期间保留
  }
}

/** 交给智能体的清单条目；先探索的菜带上 target: 'unlock'，没有这一项时照常做 */
export type AutoCookPlanParam = Pick<AutoCookPlanEntry, 'recipe' | 'portions' | 'materials'> & { target?: 'unlock' };

export function planParam(entries: readonly AutoCookPlanEntry[]): AutoCookPlanParam[] {
  return entries.map(({ recipe, portions, materials, target }) =>
    target === 'unlock' ? { recipe, portions, materials, target } : { recipe, portions, materials },
  );
}

/** 交给智能体的保留数量：去掉不起作用的项，按星级的只带大于 0 的个数 */
export function reserveParam(reserve: Readonly<Record<string, ReserveValue>>): Record<string, ReserveValue> {
  const sent: Record<string, ReserveValue> = {};
  for (const [id, value] of Object.entries(reserve)) {
    if (!reserveActive(value)) continue;
    if (isLegacyReserve(value)) {
      sent[id] = value;
      continue;
    }
    const keep = Object.fromEntries(Object.entries(value.keep).filter(([, count]) => (count ?? 0) > 0));
    sent[id] = value.stars?.length ? { stars: [...value.stars], keep } : { keep };
  }
  return sent;
}

/** 交给智能体的参数（custom_action_param 整体替换，所以每项都要给） */
/**
 * 交给智能体的参数。explore：从「自动探索」页签发起，清单里 target 为 'unlock' 的菜才按探索做；
 * 别处发起时（自动做菜页签、自动流任务选项），智能体把这样的条目当旧版「只解锁」：0 份的去掉，有份数的照常做。
 */
export function autoCookParams(plan: AutoCookPlan, explore = false): Record<string, unknown> {
  return {
    ...(explore ? { explore: true } : {}),
    plan: planParam(plan.entries),
    max_portions: 0,
    max_quality: plan.maxQuality,
    max_stars: plan.maxStars,
    reserve: reserveParam(plan.reserve),
    auto_max_batch: true,
    stop_when_daily_full: plan.stopWhenFull,
  };
}

/**
 * 按库存记录估算最多能做几份：每份给每个槽位各取一个候选食材。
 * 只算品质和星级范围内、这次读到的、扣掉保留数量后的库存（见 usableStock：每种食材按它自己的星级范围，
 * 每个星级不碰保留线）；指定了食材的槽位只用选的那几种。
 * 没有库存记录或没有槽位资料时返回 null。
 *
 * 做 k 份就是每格要 k 个、每种食材最多给出它的库存，这是一个小规模的流量问题。按 Hall 定理，
 * 做得出 k 份当且仅当任取几格，它们能用的食材库存合计都不少于 k × 格数，所以最多能做的份数是
 * 每组槽位「能用的食材库存合计 ÷ 格数」向下取整的最小值。槽位最多 4 格，只有 15 组，
 * 结果是精确的（不会像逐份贪心那样低估几格共用的食材），也不随库存和候选数指数增长。
 * 先去掉库存为 0 的候选，有一格没有可用的食材时直接返回 0。
 */
export function estimateServings(
  recipe: CuisineRecipe,
  inventory: CuisineInventory | null,
  limits: StockLimits = {},
  materials: readonly SlotMaterials[] = [],
  cap = 999,
): number | null {
  if (!inventory) return null;
  const detail = cookingDetails[recipe.name]?.slotItems;
  if (!detail?.length) return null;
  const stock = new Map<string, number>();
  const usable = (id: string) => {
    let count = stock.get(id);
    if (count === undefined) {
      count = usableStock(inventory, id, limits);
      stock.set(id, count);
    }
    return count;
  };
  const slots = detail.map((candidates, index) => {
    const chosen = chosenMaterials(materials[index]);
    return [...new Set(chosen.length ? chosen : candidates)].filter((id) => usable(id) > 0);
  });
  if (slots.some((slot) => slot.length === 0)) return 0;
  let servings = cap;
  for (let group = 1; group < 1 << slots.length; group += 1) {
    const ids = new Set<string>();
    let size = 0;
    slots.forEach((slot, index) => {
      if (!(group & (1 << index))) return;
      size += 1;
      for (const id of slot) ids.add(id);
    });
    let total = 0;
    for (const id of ids) total += usable(id);
    servings = Math.min(servings, Math.floor(total / size));
  }
  return servings;
}

/** 托盘最多放几份食材：自由烹饪和「探索菜肴」页一样是 4 份（菜谱的格数上限） */
export const SLOT_LIMIT = 4;

/** 智能体能不能探索这道菜：菜谱列表里的菜在它的「探索菜肴」页做，自由烹饪专属的菜在自由烹饪做，都最多 4 格 */
export function unlockable(recipe: CuisineRecipe): boolean {
  return recipe.ingredients.length <= SLOT_LIMIT;
}

/**
 * 还没学会的菜：记录为未解锁，或记录为待掌握（还没做过，游戏里显示「探索菜肴」）。自动做菜不收这些菜，
 * 要先在「自动探索」探索；待确认的菜照常做，做不了时智能体会跳过并说明。给了 recipe 时，智能体探索不了的菜不算
 * （自由烹饪专属菜超过三格；菜谱列表里的四格菜在它的「探索菜肴」页做，算在内）。
 * 自由烹饪专属菜没有解锁状态，只看图鉴收集（collected）：明确没收集才算没学会；没同步过万象收藏（null）时
 * 照常做，结算画面为准。
 */
export function needsUnlock(info: RecipeStatusInfo | undefined, recipe?: CuisineRecipe, collected?: boolean | null): boolean {
  if (recipe && !unlockable(recipe)) return false;
  if (recipe?.category === 'free') return collected === false;
  return info?.status === 'locked' || (info?.status === 'unlocked' && info.proficiency === 0);
}

/**
 * 「自动探索」页签的方案：每道菜都是只探索（target 'unlock'，0 份），智能体探索不了的菜去掉，
 * 不用「今日熟练度已满」。
 */
export function asExplorePlan(plan: AutoCookPlan): AutoCookPlan {
  const entries = plan.entries
    .filter((entry) => {
      const recipe = recipeById.get(entry.recipe);
      return recipe !== undefined && unlockable(recipe);
    })
    .map((entry) => ({ ...entry, portions: 0, target: 'unlock' as const }));
  return { ...plan, entries, stopWhenFull: false };
}

/**
 * 「自动做菜」的方案：只做学会了的菜，每道都是 'cook'。旧方案里标了先探索、份数 0（只探索）的菜直接去掉：
 * 照常读会变成「做到食材用完」；标了先探索又有份数的，按照常做那么多份。
 */
export function asCookPlan(plan: AutoCookPlan): AutoCookPlan {
  const entries = plan.entries
    .filter((entry) => !(entry.target === 'unlock' && entry.portions === 0))
    .map((entry) => ({ ...entry, target: 'cook' as const }));
  return { ...plan, entries };
}

/** 一次加进多道菜（菜谱页筛出的可探索的菜），已在清单里的跳过，加满为止 */
export function addPlanEntries(
  entries: readonly AutoCookPlanEntry[],
  recipes: readonly string[],
  target: AutoCookTarget = 'cook',
): AutoCookPlanEntry[] {
  return recipes.reduce<AutoCookPlanEntry[]>((next, recipe) => addPlanEntry(next, recipe, undefined, target), [...entries]);
}

/**
 * 能加进「自动探索」的菜：在菜谱列表的分页签里、还没学会、自由烹饪放得下；
 * 或者是自由烹饪专属的菜，图鉴里还没收集（``collected``）
 */
export function explorable(info: RecipeStatusInfo | undefined, recipe: CuisineRecipe, collected: boolean | null = false): boolean {
  // 自由烹饪专属菜只认图鉴收集：没同步过万象收藏（null）时不知道收没收集，不探索，免得每次都重做一次
  if (recipe.category === 'free') return unlockable(recipe) && collected === false;
  return plannable(recipe) && needsUnlock(info, recipe);
}

/**
 * 探索清单里还要留着的菜：记录明确是已学会的（自由烹饪专属菜是图鉴已收集）去掉，
 * 状态待确认的留着，所以记录还没读出来时不会误删。
 */
export function stillToExplore(
  entries: readonly AutoCookPlanEntry[],
  statusById: ReadonlyMap<string, RecipeStatusInfo>,
  collected: ReadonlySet<string> = new Set(),
): AutoCookPlanEntry[] {
  return entries.filter((entry) => {
    const recipe = recipeById.get(entry.recipe);
    if (!recipe) return false;
    if (recipe.category === 'free') return !collected.has(recipe.id);
    const info = statusById.get(recipe.id);
    return !(info?.status === 'unlocked' && !needsUnlock(info));
  });
}

/** 先探索的菜默认只探索（0 份），其余默认一轮 5 份 */
export function defaultPortions(target: AutoCookTarget): number {
  return target === 'unlock' ? 0 : PORTIONS_PER_ROUND;
}

/*
 * 方案里的菜和保留数量的增删改。工作台的 store 和任务选项的编辑器共用：都返回新的值，
 * 加满、重复或越界时原样返回；份数的上下限在这里取，其余的校验交给 sanitizePlan / sanitizeReserve。
 */

export function addPlanEntry(
  entries: readonly AutoCookPlanEntry[],
  recipe: string,
  portions?: number,
  target: AutoCookTarget = 'cook',
): AutoCookPlanEntry[] {
  if (entries.length >= AUTO_COOK_MAX_DISHES || entries.some((entry) => entry.recipe === recipe)) return [...entries];
  return [...entries, { recipe, portions: clampPortions(portions ?? defaultPortions(target)), materials: [], target }];
}

export function removePlanEntry(entries: readonly AutoCookPlanEntry[], recipe: string): AutoCookPlanEntry[] {
  return entries.filter((entry) => entry.recipe !== recipe);
}

export function movePlanEntry(entries: readonly AutoCookPlanEntry[], recipe: string, offset: -1 | 1): AutoCookPlanEntry[] {
  const next = [...entries];
  const from = next.findIndex((entry) => entry.recipe === recipe);
  const to = from + offset;
  if (from < 0 || to < 0 || to >= next.length) return next;
  [next[from], next[to]] = [next[to], next[from]];
  return next;
}

function updateEntry(
  entries: readonly AutoCookPlanEntry[],
  recipe: string,
  change: (entry: AutoCookPlanEntry) => AutoCookPlanEntry,
): AutoCookPlanEntry[] {
  return entries.map((entry) => (entry.recipe === recipe ? change(entry) : entry));
}

export function setPlanPortions(entries: readonly AutoCookPlanEntry[], recipe: string, portions: number): AutoCookPlanEntry[] {
  return updateEntry(entries, recipe, (entry) => ({ ...entry, portions: clampPortions(portions) }));
}

export function setPlanMaterial(
  entries: readonly AutoCookPlanEntry[],
  recipe: string,
  slot: number,
  material: SlotMaterials,
): AutoCookPlanEntry[] {
  return updateEntry(entries, recipe, (entry) => {
    const materials = [...entry.materials];
    materials[slot] = material;
    return { ...entry, materials };
  });
}

/** 这一项按星级的形式：旧格式的一个数换成空的按星级（不猜怎么拆分合计数） */
function entryOf(value: ReserveValue | undefined): ReserveEntry {
  return value === undefined || isLegacyReserve(value) ? { keep: {} } : value;
}

/** 加一种要保留的食材：按星级，都先填 0，星级范围按全局；已经有了就原样返回 */
export function addReserve(reserve: Readonly<Record<string, ReserveValue>>, material: string): Record<string, ReserveValue> {
  return material in reserve ? { ...reserve } : { ...reserve, [material]: { keep: {} } };
}

export function removeReserve(reserve: Readonly<Record<string, ReserveValue>>, material: string): Record<string, ReserveValue> {
  const next = { ...reserve };
  delete next[material];
  return next;
}

/**
 * 设一种食材某个星级的保留个数（个数的取整和上下限交给 sanitizeReserve）。
 * 旧格式的一项一改就换成按星级：只填这一级，其余为 0，不自动拆分原来的合计数。
 */
export function setReserveKeep(
  reserve: Readonly<Record<string, ReserveValue>>,
  material: string,
  level: ReserveLevel,
  count: number,
): Record<string, ReserveValue> {
  const entry = entryOf(reserve[material]);
  const keep = { ...entry.keep, [String(level)]: Number.isFinite(count) ? count : 0 };
  return { ...reserve, [material]: { ...entry, keep } };
}

/**
 * 设一种食材能用哪些星级，其余的全部保留（∞）；空数组表示不单独设，按全局的「默认可用星级」。
 * 旧格式的一项一改就换成按星级，各星级保留先填 0。
 */
export function setReserveStars(
  reserve: Readonly<Record<string, ReserveValue>>,
  material: string,
  stars: readonly AutoCookStars[],
): Record<string, ReserveValue> {
  const entry = entryOf(reserve[material]);
  const chosen = AUTO_COOK_STARS.filter((level) => stars.includes(level));
  return { ...reserve, [material]: chosen.length ? { stars: chosen, keep: entry.keep } : { keep: entry.keep } };
}

/** 输入框里填的：个数；'all' 是全部保留（inf、-1 或 ∞）；还没输完或认不出时是 null */
export function parseReserveCount(text: string): number | 'all' | null {
  const plain = text.normalize('NFKC').replace(/\s/g, '').toLowerCase();
  if (/^∞+$|(?:[-−]1|inf)$/.test(plain)) return 'all';
  const digits = plain.replace(/∞/g, ''); // 在 ∞ 旁边直接输入个数
  return /^\d+$/.test(digits) ? Number(digits) : null;
}

/**
 * 填一个星级留几个；'all' 是全部保留，这个星级一个都不用。`maxStars` 是默认可用星级，没单独设过星级时从它开始算。
 * 填了个数的星级就能用。不能让所有星级都全部保留：智能体不接受一个星级都没有的设置，这时原样返回。
 */
export function setReserveLevel(
  reserve: Readonly<Record<string, ReserveValue>>,
  material: string,
  level: ReserveLevel,
  count: number | 'all',
  maxStars?: AutoCookStars,
): Record<string, ReserveValue> {
  const allowed = reserveStars(material, reserve[material], maxStars);
  const stars = (levels: readonly ReserveLevel[]) => AUTO_COOK_STARS.filter((star) => levels.includes(star));
  if (count !== 'all') {
    const next = setReserveKeep(reserve, material, level, count);
    return allowed.includes(level) ? next : setReserveStars(next, material, stars([...allowed, level]));
  }
  const rest = stars(allowed.filter((other) => other !== level));
  return rest.length ? setReserveStars(reserve, material, rest) : { ...reserve };
}

/*
 * 自动流任务选项里的清单和保留数量（JSON 文本，形状见 cookingPlanOption.ts）和编辑组件之间的换算。
 * 读的时候按方案的规则去掉认不出的菜和食材；写回的形状和 autoCookParams 交给智能体的一样。
 */

/** 选项里的菜谱清单；不是 JSON 或形状不对时返回 null */
export function planFromOption(value: string): AutoCookPlanEntry[] | null {
  const raw = readPlanOption(value);
  return raw && asCookPlan(sanitizePlan({ entries: raw })).entries;
}

/** 选项里的保留数量；不是 JSON 或形状不对时返回 null */
export function reserveFromOption(value: string): Record<string, ReserveValue> | null {
  const raw = readReserveOption(value);
  return raw && sanitizeReserve(raw);
}

export function planOptionValue(entries: readonly AutoCookPlanEntry[]): string {
  return JSON.stringify(planParam(asCookPlan(sanitizePlan({ entries })).entries));
}

/** 和 autoCookParams 的 reserve 一样，只是留着 0 和不起作用的项：编辑时把个数清空，这一行不会消失 */
export function reserveOptionValue(reserve: Readonly<Record<string, ReserveValue>>): string {
  return JSON.stringify(sanitizeReserve(reserve));
}
