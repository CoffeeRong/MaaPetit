import i18n from '@/i18n';
import { dispatchWorkbenchProgressReload } from '@/hooks/useSaveWorkbenchProgress';
import { creatures, findFishCreatureId } from './handbookCreatures';
import { FISH_TRAD_TO_SIMP } from './fishRarity';
import { CROP_CATALOG } from './cropPlantingData';
import { CUISINE_RECIPES, LEGACY_RECIPE_ID_MAP } from './cuisineRecipes';
import { flowerTargets } from './handbookFlowers';
import { flowerKey, getAllBaseFlowerKeys, getFlowerIconName } from './flowerHybrid';
import { readKnownProgress } from './handbook';
import { getMaterialByName } from './materialPrices';
import type { LivingCatalog, LivingCatalogId } from './livingCatalog';

export const CREATURE_TABS = ['fish', 'land', 'star'] as const;
export type CreatureTab = (typeof CREATURE_TABS)[number];
const CREATURE_KINDS = { fish: 'fish', land: 'insect', star: 'shore' } as const;
/** 家具和服饰的页签，名字和 agent 的 next/l2/album.py 一致 */
export const FURNITURE_TABS = [
  'furniture-living', 'furniture-functional', 'furniture-interior', 'furniture-decor', 'furniture-plants',
  'furniture-outdoor', 'furniture-other',
] as const;
export const CLOTHING_TABS = [
  'clothing-one-pieces', 'clothing-tops', 'clothing-bottoms', 'clothing-socks', 'clothing-shoes',
  'clothing-accessories', 'clothing-hair', 'clothing-brows', 'clothing-eyes', 'clothing-tools',
] as const;
export type AlbumTab = CreatureTab | 'crop' | 'flower' | 'dishes'
  | (typeof FURNITURE_TABS)[number] | (typeof CLOTHING_TABS)[number];
export type AlbumSectionKey = 'creature' | 'plant' | 'dishes' | LivingCatalogId;
/** `missing`：明确没收集的物品名。只有家具、服饰有，而且要求过、整页都看全了才有 */
export type AlbumResults = Partial<Record<AlbumTab, { count: number; names: string[]; missing?: string[] }>>;

export const ALBUM_SECTIONS: readonly { key: AlbumSectionKey; tabs: readonly AlbumTab[] }[] = [
  { key: 'creature', tabs: CREATURE_TABS },
  { key: 'plant', tabs: ['crop', 'flower'] },
  { key: 'dishes', tabs: ['dishes'] },
  { key: 'furniture', tabs: FURNITURE_TABS },
  { key: 'clothing', tabs: CLOTHING_TABS },
];
export const ALBUM_TABS: readonly AlbumTab[] = ALBUM_SECTIONS.flatMap(({ tabs }) => tabs);

/** 页签属于家具还是服饰；其他分类为 null */
export function livingSectionOf(tab: AlbumTab): LivingCatalogId | null {
  if (tab.startsWith('furniture-')) return 'furniture';
  return tab.startsWith('clothing-') ? 'clothing' : null;
}

// 两份物品表比较大，同步到它们时才加载（loadLivingNames）
const livingCatalogs = new Map<LivingCatalogId, LivingCatalog>();

/** 按扫描结果加载要用的物品表；规划同步和核对名字之前调用 */
export async function loadLivingNames(results: AlbumResults | null | undefined): Promise<void> {
  const needed = new Set((Object.keys(results ?? {}) as AlbumTab[]).map(livingSectionOf));
  if (needed.has('furniture') && !livingCatalogs.has('furniture')) {
    livingCatalogs.set('furniture', (await import('./furnitureCatalog')).furnitureCatalog);
  }
  if (needed.has('clothing') && !livingCatalogs.has('clothing')) {
    livingCatalogs.set('clothing', (await import('./clothingCatalog')).clothingCatalog);
  }
}

type Id = number | string;

/** 默认同步的页签：生物、植物、菜肴 */
const DEFAULT_TABS: readonly AlbumTab[] = ALBUM_TABS.filter((tab) => livingSectionOf(tab) === null);

export interface AlbumSuggestion {
  tab: AlbumTab;
  index: number;
  raw: string;
  candidates: string[];
}

export interface AlbumTabSummary {
  tab: AlbumTab;
  matched: number;
  expected: number;
  unmatched: string[];
  suggestions: AlbumSuggestion[];
  blankCount: number;
}

export class AlbumMismatchError extends Error {
  readonly mismatches: AlbumTabSummary[];

  constructor(mismatches: AlbumTabSummary[]) {
    const first = mismatches[0];
    super(i18n.t('album.mismatch', {
      tab: i18n.t(`album.${first.tab}`),
      found: first.matched,
      expected: first.expected,
    }));
    this.mismatches = mismatches;
  }
}

/** 菜品收集存在游戏当前账号的料理记录里，由料理记录 store 提供读写；值是菜谱 id 数组的 JSON */
export interface DishProgressStorage {
  /** 同步前调用：对齐到游戏当前账号并读到最新的记录，返回这个账号；记录读不到时为 null */
  prepare?: () => Promise<string | null>;
  getItem: (key: string) => string | null;
  /** 写入菜品收集；返回 Promise 时等它写完，写盘失败时 reject */
  setItem: (key: string, value: string) => void | Promise<void>;
}

/** 菜品收集组的键沿用旧的 localStorage 键名，但读写走 DishProgressStorage */
const DISH_PROGRESS_KEY = 'maapetit-cuisine-owned-v1';
let dishStorage: DishProgressStorage | null = null;

export function setDishProgressStorage(storage: DishProgressStorage | null): void {
  dishStorage = storage;
}

/** 读一组收集进度的原始值（用于同步前后比对） */
export function readAlbumProgress(key: string): string | null {
  if (key === DISH_PROGRESS_KEY) return dishStorage?.getItem(key) ?? null;
  return localStorage.getItem(key);
}

/** 同步前把菜品收集对齐到游戏当前账号，返回这个账号（食材收集也写进它）；读不到记录时为 null */
export async function prepareDishProgress(): Promise<string | null> {
  return (await dishStorage?.prepare?.()) ?? null;
}

export interface AlbumStorageChange {
  group: 'creature' | 'crop' | 'flower' | 'cuisine' | LivingCatalogId;
  key: string;
  before: string | null;
  next: Id[];
  added: number;
  removed: number;
}

export interface AlbumStorageSnapshot {
  key: string;
  before: string | null;
}

export interface AlbumSyncPlan {
  changes: AlbumStorageChange[];
  groupSnapshots: AlbumStorageSnapshot[];
  summaries: AlbumTabSummary[];
  completedTabs: AlbumTab[];
  totalMatched: number;
  totalAdded: number;
  totalRemoved: number;
  totalUnmatched: number;
  totalShortfall: number;
  totalMissing: number;
  overwrite: boolean;
  partial: boolean;
}

const OCR_ALIASES = new Map<string, string>([
  ['彩石螃皱', '彩石鳑鲏'],
  ['彩石鳑皱', '彩石鳑鲏'],
  ['彩石旁鲏', '彩石鳑鲏'],
  ['彩虹鱵', '彩虹鱥'],
  ['彩虹鱼', '彩虹鱥'],
  ['黄金突额隆头鱼', '金黄突额隆头鱼'],
  ['梦幻蒜蓉海鲜咖哩', '梦幻蒜蓉海鲜咖'],
  // 不是读错：游戏里叫「三角簇眉」，图鉴资料里少一个字
  ['三角簇眉', '三角眉'],
]);

// Only character variants found in album names. Keep lookalike guesses out of overwrite mode.
const ALBUM_TRAD_TO_SIMP: Readonly<Record<string, string>> = {
  ...FISH_TRAD_TO_SIMP,
  叢: '丛', 絲: '丝', 兩: '两', 豐: '丰', 鄉: '乡', 亞: '亚', 優: '优', 偽: '伪',
  蘭: '兰', 軍: '军', 沖: '冲', 涼: '凉', 鳳: '凤', 擊: '击', 劍: '剑', 醫: '医',
  葉: '叶', 號: '号', 園: '园', 殼: '壳', 壺: '壶', 夾: '夹', 婦: '妇', 宮: '宫',
  寬: '宽', 對: '对', 壽: '寿', 層: '层', 巖: '岩', 慶: '庆', 異: '异', 報: '报',
  擁: '拥', 撻: '挞', 撈: '捞', 搖: '摇', 斕: '斓', 斷: '断', 無: '无', 時: '时',
  曉: '晓', 機: '机', 雜: '杂', 極: '极', 槍: '枪', 樹: '树', 夢: '梦', 檳: '槟',
  氣: '气', 漢: '汉', 湯: '汤', 溝: '沟', 潔: '洁', 濃: '浓', 滿: '满', 漿: '浆',
  靈: '灵', 燦: '灿', 燉: '炖', 熗: '炝', 熾: '炽', 爛: '烂', 燒: '烧', 燴: '烩',
  愛: '爱', 牽: '牵', 獨: '独', 貍: '狸', 貓: '猫', 環: '环', 畫: '画', 暢: '畅',
  盤: '盘', 碩: '硕', 禮: '礼', 禿: '秃', 種: '种', 篤: '笃', 筍: '笋', 紗: '纱',
  細: '细', 絨: '绒', 絢: '绚', 絳: '绛', 繡: '绣', 綺: '绮', 緋: '绯', 維: '维',
  綿: '绵', 綠: '绿', 緣: '缘', 網: '网', 膽: '胆', 勝: '胜', 脈: '脉', 腳: '脚',
  艷: '艳', 莧: '苋', 蘋: '苹', 薈: '荟', 蕁: '荨', 蓮: '莲', 獲: '获', 蘿: '萝',
  螢: '萤', 營: '营', 薩: '萨', 蔥: '葱', 蟲: '虫', 蝦: '虾', 蟻: '蚁', 蠶: '蚕',
  蟶: '蛏', 蛺: '蛱', 蝸: '蜗', 貝: '贝', 賽: '赛', 轟: '轰', 輻: '辐', 過: '过',
  跡: '迹', 醬: '酱', 釀: '酿', 鈴: '铃', 鋪: '铺', 鍋: '锅', 鋸: '锯', 鍬: '锹',
  長: '长', 陸: '陆', 雛: '雏', 霧: '雾', 靚: '靓', 頂: '顶', 頸: '颈', 顏: '颜',
  風: '风', 飯: '饭', 飲: '饮', 餃: '饺', 餅: '饼', 駐: '驻', 髏: '髅', 鮑: '鲍',
  鮮: '鲜', 鳥: '鸟', 鵝: '鹅', 鶴: '鹤', 鷹: '鹰', 麥: '麦', 龜: '龟', 麵: '面',
  蔔: '卜', 穀: '谷', 捲: '卷', 醃: '腌', 鬆: '松', 蹟: '迹', 鯗: '鲞', 遊: '游',
  // 看起来几乎一样、经常认错的字：「向日葵」「假日」系列，「嘭嘭」系列；鬓只有一件
  曰: '日', 膨: '嘭', 鬢: '鬓',
  餘: '余', 薑: '姜', 乾: '干', 祕: '秘', 後: '后', 醜: '丑', 穫: '获',
};

function foldVariants(name: string): string {
  return Array.from(name, (ch) => ALBUM_TRAD_TO_SIMP[ch] ?? ch).join('');
}

function normalizeName(raw: string): string {
  return raw
    .normalize('NFKC')
    .replace(/[\s·・\-－_'"“”‘’()（）[\]【】]+/g, '')
    .trim();
}

/** True when `a` and `b` differ by at most 1 edit (insert, delete, or substitute) by Unicode code points. */
function isEditDistanceOne(a: string, b: string): boolean {
  const charsA = [...a];
  const charsB = [...b];
  const la = charsA.length;
  const lb = charsB.length;
  if (Math.abs(la - lb) > 1) return false;
  if (la === lb) {
    let diffs = 0;
    for (let i = 0; i < la; i++) {
      if (charsA[i] !== charsB[i] && ++diffs > 1) return false;
    }
    return diffs === 1;
  }
  const shorter = la < lb ? charsA : charsB;
  const longer = la < lb ? charsB : charsA;
  let i = 0;
  let j = 0;
  let skipped = false;
  while (i < shorter.length && j < longer.length) {
    if (shorter[i] === longer[j]) {
      i++;
      j++;
    } else if (skipped) {
      return false;
    } else {
      skipped = true;
      j++;
    }
  }
  return true;
}

/** Suggestions never resolve an ID. A user choice must go through the normal planner again. */
function suggestNames(
  tab: AlbumTab,
  raw: string,
  entries: readonly [string, Id][],
  matched: ReadonlySet<Id>,
): string[] {
  const name = foldVariants(normalizeName(raw));
  const nameLen = [...name].length;
  if (nameLen < 2) return [];
  const knownFish = tab === 'fish' ? findFishCreatureId(name) : undefined;
  const options = new Map<Id, { label: string; rank: number }>();
  for (const [label, id] of entries) {
    if (matched.has(id)) continue;
    const candidate = foldVariants(normalizeName(label));
    const known = id === knownFish || candidate === name;
    if (!known && !isEditDistanceOne(name, candidate)) continue;
    // Prioritize known OCR variants, then a substitution over adding/removing a character.
    const rank = known ? 0 : [...candidate].length === nameLen ? 1 : 2;
    if (rank < (options.get(id)?.rank ?? Infinity)) options.set(id, { label, rank });
  }
  return [...options.values()].sort((a, b) => a.rank - b.rank).slice(0, 6).map(({ label }) => label);
}

interface ResolvedTab {
  ids: Id[];
  /** 名字明确读成「没收集」的物品 */
  missing: Id[];
  summary: AlbumTabSummary;
}

function resolveTab(
  tab: AlbumTab,
  results: AlbumResults,
  entries: readonly [string, Id][],
  allowFuzzy: boolean,
): ResolvedTab | null {
  if (!Object.prototype.hasOwnProperty.call(results, tab) || results[tab] === undefined) {
    return null;
  }
  const result = results[tab];
  if (!result || typeof result !== 'object') {
    throw new Error(i18n.t('album.invalid'));
  }
  const { names, count, missing: missingNames = [] } = result;
  for (const list of [names, missingNames]) {
    if (!Array.isArray(list) || list.some((name) => typeof name !== 'string')) {
      throw new Error(i18n.t('album.invalid'));
    }
  }
  if (!Number.isSafeInteger(count) || count < 0) {
    throw new Error(i18n.t('album.invalid'));
  }

  const byNormalized = new Map<string, Id>();
  // A folded name shared by distinct IDs must not fall through to fuzzy matching.
  const byVariant = new Map<string, Id | null>();
  const normalizedEntries: [string, Id][] = [];
  for (const [label, id] of entries) {
    const norm = normalizeName(label);
    if (!norm) continue;
    byNormalized.set(norm, id);
    const folded = foldVariants(norm);
    const previous = byVariant.get(folded);
    byVariant.set(folded, previous === undefined || previous === id ? id : null);
    normalizedEntries.push([norm, id]);
  }

  const exactId = (raw: string): Id | null | undefined => {
    const clean = normalizeName(raw);
    return clean ? byNormalized.get(clean) ?? byVariant.get(foldVariants(clean)) : undefined;
  };
  // 一字不差地读成「没收集」的物品，不会是另一个读错的已收集名字
  const notCollected = new Set<Id>();
  for (const raw of missingNames) {
    const id = exactId(raw);
    if (id != null) notCollected.add(id);
  }

  const ids = new Set<Id>();
  const unmatched: string[] = [];
  const missing: number[] = [];
  let blankCount = 0;
  for (const [index, raw] of names.entries()) {
    const clean = normalizeName(raw);
    if (!clean) {
      blankCount++;
      continue;
    }
    const folded = foldVariants(clean);
    const alias = OCR_ALIASES.get(clean) ?? OCR_ALIASES.get(folded);
    let matchedId =
      byNormalized.get(clean) ??
      (alias ? (byNormalized.get(alias) ?? byVariant.get(foldVariants(alias))) : undefined) ??
      byVariant.get(folded);
    // Fishing lookalikes (e.g. 赤紅 → 赤魟) are only safe for incremental scans.
    if (tab === 'fish' && allowFuzzy && matchedId === undefined) {
      matchedId = findFishCreatureId(clean);
    }
    if (allowFuzzy && matchedId === undefined && [...clean].length >= 3) {
      // Allow short names only for one extra edge letter (z香鱼), not an interior edit.
      // Include longer competing names in the same uniqueness check before accepting it.
      const edge = /^(?:[a-zA-Z](\p{Script=Han}{2,})|(\p{Script=Han}{2,})[a-zA-Z])$/u.exec(folded);
      const edgeId = edge ? byVariant.get(edge[1] ?? edge[2]) : undefined;
      // 多出一个字母的短名字正好是「没收集」的那件时，不去猜是不是别的物品，留给用户核对
      let fuzzyMatch = edgeId != null && notCollected.has(edgeId) ? null : edgeId;
      for (const [candidate, candidateId] of fuzzyMatch === null ? [] : normalizedEntries) {
        if ([...candidate].length < 3 || candidateId === fuzzyMatch) continue;
        if (notCollected.has(candidateId) || !isEditDistanceOne(folded, foldVariants(candidate))) continue;
        if (fuzzyMatch !== undefined) {
          fuzzyMatch = null;
          break;
        }
        fuzzyMatch = candidateId;
      }
      matchedId = fuzzyMatch;
    }
    if (matchedId != null) {
      ids.add(matchedId);
    } else {
      unmatched.push(raw.trim());
      missing.push(index);
    }
  }

  return {
    ids: [...ids],
    missing: [...notCollected].filter((id) => !ids.has(id)),
    summary: {
      tab,
      matched: ids.size,
      expected: count,
      unmatched,
      suggestions: missing.flatMap((index) => {
        const raw = names[index];
        const candidates = suggestNames(tab, raw, entries, new Set([...ids, ...notCollected]));
        return candidates.length ? [{ tab, index, raw, candidates }] : [];
      }),
      blankCount,
    },
  };
}

const KNOWN_CREATURE_IDS = new Set(creatures.map((c) => c.id));

export function readCreatureCounts() {
  const owned = readKnownProgress('maapetit-creature-owned-v1', KNOWN_CREATURE_IDS);
  const counts = {} as Record<CreatureTab, { owned: number; total: number }>;
  for (const tab of CREATURE_TABS) {
    const items = creatures.filter((c) => c.kind === CREATURE_KINDS[tab]);
    counts[tab] = { owned: items.filter((c) => owned.has(c.id)).length, total: items.length };
  }
  return counts;
}

const KNOWN_CROP_IDS = new Set<Id>(CROP_CATALOG.flatMap((c) => c.fruits.map((f) => f.id)));
const KNOWN_FLOWER_IDS = new Set<Id>(
  Array.from(flowerTargets.values(), ({ family, color }) => flowerKey(family, color)),
);
const KNOWN_CUISINE_IDS = new Set<Id>(CUISINE_RECIPES.map((r) => r.id));

function defaultOwnedIds(
  group: AlbumStorageChange['group'],
  knownIds: ReadonlySet<Id>,
): Set<Id> {
  if (group === 'flower') {
    // Match FlowerWorkbenchModal.loadOwnedSet(), which defaults unset/corrupt storage to base flowers.
    return new Set<Id>(getAllBaseFlowerKeys().filter((id) => knownIds.has(id)));
  }
  return new Set<Id>();
}

/** Read and normalize existing workbench progress, matching legacy ID migration and corrupt-JSON tolerance. */
function readStoredOwnedIds(
  group: AlbumStorageChange['group'],
  raw: string | null,
  knownIds: ReadonlySet<Id>,
): { ids: Set<Id>; validStorage: boolean } {
  if (raw === null) return { ids: defaultOwnedIds(group, knownIds), validStorage: true };
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ids: defaultOwnedIds(group, knownIds), validStorage: false };
  }
  if (!Array.isArray(parsed)) {
    return { ids: defaultOwnedIds(group, knownIds), validStorage: false };
  }

  const normalized = new Set<Id>();
  for (const item of parsed) {
    if (group === 'crop') {
      if (typeof item === 'number' && Number.isSafeInteger(item) && knownIds.has(item)) {
        normalized.add(item);
      }
      continue;
    }
    if (typeof item !== 'string') continue;
    let id = item;
    if (group === 'flower' && id === 'daisy:champagne') {
      id = 'daisy:pastel_pink';
    } else if (group === 'cuisine') {
      id = LEGACY_RECIPE_ID_MAP[id] ?? id;
    }
    if (knownIds.has(id)) {
      normalized.add(id);
    }
  }
  return { ids: normalized, validStorage: true };
}

function catalogEntriesForTab(tab: AlbumTab): [string, Id][] {
  const living = livingSectionOf(tab);
  if (living) {
    // 游戏的页签和图鉴的分类不是一一对应，而每边的名字都不重复，所以在整份图鉴里找
    const catalog = livingCatalogs.get(living);
    if (!catalog) throw new Error(`the ${living} catalog is not loaded`);
    return catalog.items.map((item) => [item.name, String(item.id)]);
  }
  if (tab === 'fish' || tab === 'land' || tab === 'star') {
    const kind = CREATURE_KINDS[tab];
    return creatures.filter((c) => c.kind === kind).map((c) => [c.names['zh-CN'], c.id]);
  }
  if (tab === 'crop') {
    return CROP_CATALOG.flatMap((c) => c.fruits.map((f) => [f.name, f.id] as [string, number]));
  }
  if (tab === 'flower') {
    return Array.from(flowerTargets.values()).flatMap(({ family, color }) => {
      const iconName = getFlowerIconName(family, color);
      const id = flowerKey(family, color);
      const pairs: [string, string][] = [[iconName, id]];
      if (family === 'portulaca') {
        pairs.push([iconName.replace('大花马齿苋', '马齿苋'), id]);
      }
      return pairs;
    });
  }
  return CUISINE_RECIPES.map((r) => [r.name, r.id]);
}

/** Material categories that 万象收藏 covers; forage and basic materials are not in it. */
export type CollectedCategory = 'aquatic' | 'coastal' | 'crop' | 'flower';

/**
 * Cooking ingredients the handbook marks as collected, as material ids.
 * `categories` lists only the groups that have saved progress, so a group the user never
 * synced or ticked reads as "unknown" rather than "nothing collected".
 */
export function collectedIngredients(): { items: string[]; categories: CollectedCategory[] } {
  const names = new Set<string>();
  const categories: CollectedCategory[] = [];
  const stored = (group: 'creature' | 'crop' | 'flower', knownIds: ReadonlySet<Id>) => {
    const raw = localStorage.getItem(`maapetit-${group}-owned-v1`);
    if (raw === null) return null;
    const { ids, validStorage } = readStoredOwnedIds(group, raw, knownIds);
    return validStorage ? ids : null;
  };
  const creatureIds = stored('creature', KNOWN_CREATURE_IDS);
  if (creatureIds) {
    categories.push('aquatic', 'coastal');
    for (const creature of creatures) {
      if (creature.kind !== CREATURE_KINDS.land && creatureIds.has(creature.id)) names.add(creature.names['zh-CN']);
    }
  }
  const cropIds = stored('crop', KNOWN_CROP_IDS);
  if (cropIds) {
    categories.push('crop');
    for (const crop of CROP_CATALOG) for (const fruit of crop.fruits) if (cropIds.has(fruit.id)) names.add(fruit.name);
  }
  const flowerIds = stored('flower', KNOWN_FLOWER_IDS);
  if (flowerIds) {
    categories.push('flower');
    for (const { family, color } of flowerTargets.values()) {
      if (flowerIds.has(flowerKey(family, color))) names.add(getFlowerIconName(family, color));
    }
  }
  const covered = new Set<string>(categories);
  const items = new Set<string>();
  for (const name of names) {
    const material = getMaterialByName(name);
    if (material && covered.has(material.category)) items.add(String(material.id));
  }
  return { items: [...items].sort(), categories };
}

/** Resolve a catalog label (or variant alias) on a tab to its canonical item ID. */
export function resolveAlbumItemId(tab: AlbumTab, label: string): Id | null {
  const clean = normalizeName(label);
  if (!clean) return null;
  const folded = foldVariants(clean);
  const alias = OCR_ALIASES.get(clean) ?? OCR_ALIASES.get(folded);
  const aliasFolded = alias ? foldVariants(alias) : null;
  for (const [entryLabel, id] of catalogEntriesForTab(tab)) {
    const norm = normalizeName(entryLabel);
    if (norm === clean || (alias && norm === alias)) return id;
    const entryFolded = foldVariants(norm);
    if (entryFolded === folded || (aliasFolded && entryFolded === aliasFolded)) return id;
  }
  return null;
}

/**
 * Compute an album sync plan without mutating `localStorage` or the cooking record.
 *
 * - Incremental mode (`overwrite = false`): merges matched IDs even if individual names fail OCR,
 *   allowing unique edit-distance-1 recovery and returning unmatched diagnostics in `summaries`.
 * - Overwrite mode (`overwrite = true`): disables fuzzy edit-distance matching and requires exact
 *   count match on every scanned tab before allowing deletions, protecting manual progress.
 * - Furniture and clothing: the game's list also names what is not collected, so overwriting only
 *   unticks items read that way. Nothing else is removed, and a misread name blocks nothing.
 *
 * Call `loadLivingNames(results)` first.
 */
export function planAlbumSync(results: AlbumResults, overwrite: boolean): AlbumSyncPlan {
  const completedTabs = ALBUM_TABS.filter((tab) => results[tab] !== undefined);
  if (!completedTabs.length) throw new Error(i18n.t('album.empty'));

  const resolved: Partial<Record<AlbumTab, ResolvedTab>> = {};
  for (const tab of completedTabs) {
    const allowFuzzy = !overwrite || livingSectionOf(tab) !== null;
    const item = resolveTab(tab, results, catalogEntriesForTab(tab), allowFuzzy);
    if (item) resolved[tab] = item;
  }

  const summaries: AlbumTabSummary[] = [];
  for (const tab of completedTabs) {
    const item = resolved[tab];
    if (item) summaries.push(item.summary);
  }

  // Overwrite safety: verify exact match on every scanned tab before allowing destructive replace.
  if (overwrite) {
    const mismatches = summaries.filter((summary) =>
      livingSectionOf(summary.tab) === null && summary.matched !== summary.expected);
    if (mismatches.length) throw new AlbumMismatchError(mismatches);
  }

  const groupSpecs: {
    group: AlbumStorageChange['group'];
    tabs: readonly AlbumTab[];
    knownIds: ReadonlySet<Id>;
    /** 覆盖时只取消读成「没收集」的，不整组替换 */
    keepUnseen?: boolean;
  }[] = [
    { group: 'creature', tabs: CREATURE_TABS, knownIds: KNOWN_CREATURE_IDS },
    { group: 'crop', tabs: ['crop'], knownIds: KNOWN_CROP_IDS },
    { group: 'flower', tabs: ['flower'], knownIds: KNOWN_FLOWER_IDS },
    { group: 'cuisine', tabs: ['dishes'], knownIds: KNOWN_CUISINE_IDS },
    ...(['furniture', 'clothing'] as const).flatMap((group) => {
      const catalog = livingCatalogs.get(group);
      const tabs = group === 'furniture' ? FURNITURE_TABS : CLOTHING_TABS;
      return catalog ? [{ group, tabs, knownIds: catalog.ids, keepUnseen: true }] : [];
    }),
  ];

  const changes: AlbumStorageChange[] = [];
  const groupSnapshots: AlbumStorageSnapshot[] = [];
  for (const spec of groupSpecs) {
    const present = spec.tabs.filter((tab) => resolved[tab] !== undefined);
    if (!present.length) continue;
    const allGroupTabsPresent = present.length === spec.tabs.length;
    const replaceGroup = overwrite && allGroupTabsPresent && !spec.keepUnseen;
    const droppedIds = overwrite && spec.keepUnseen ? present.flatMap((tab) => resolved[tab]!.missing) : [];
    const mergedIds = present.flatMap((tab) => resolved[tab]!.ids);
    const key = `maapetit-${spec.group}-owned-v1`;
    const before = readAlbumProgress(key);
    groupSnapshots.push({ key, before });
    if (!replaceGroup && mergedIds.length === 0 && droppedIds.length === 0) continue;

    const { ids: oldSet, validStorage } = readStoredOwnedIds(spec.group, before, spec.knownIds);
    const nextSet = new Set<Id>(replaceGroup ? mergedIds : oldSet);
    for (const id of droppedIds) nextSet.delete(id);
    for (const id of mergedIds) nextSet.add(id);
    let added = 0;
    let removed = 0;
    for (const id of nextSet) if (!oldSet.has(id)) added++;
    for (const id of oldSet) if (!nextSet.has(id)) removed++;

    const needsWrite =
      added > 0 ||
      removed > 0 ||
      !validStorage ||
      (replaceGroup && spec.group === 'flower' && before === null && nextSet.size === 0);

    if (needsWrite) {
      changes.push({
        group: spec.group,
        key,
        before,
        next: [...nextSet],
        added,
        removed,
      });
    }
  }

  const totalUnmatched = summaries.reduce((sum, s) => sum + s.unmatched.length, 0);
  const totalShortfall = summaries.reduce((sum, s) => sum + Math.max(0, s.expected - s.matched), 0);
  const totalMissing = summaries.reduce(
    (sum, s) => sum + Math.max(s.unmatched.length, Math.max(0, s.expected - s.matched)),
    0,
  );

  return {
    changes,
    groupSnapshots,
    summaries,
    completedTabs,
    totalMatched: summaries.reduce((sum, s) => sum + s.matched, 0),
    totalAdded: changes.reduce((sum, c) => sum + c.added, 0),
    totalRemoved: changes.reduce((sum, c) => sum + c.removed, 0),
    totalUnmatched,
    totalShortfall,
    totalMissing,
    overwrite,
    partial: completedTabs.length !== DEFAULT_TABS.length || completedTabs.some((tab) => !DEFAULT_TABS.includes(tab)),
  };
}

/**
 * Commit a computed `AlbumSyncPlan` atomically and notify all workbenches. The `localStorage`
 * groups are written first; the dishes go to the cooking record last and are awaited, so a refused
 * or failed record write rolls the `localStorage` groups back and rejects without notifying anyone.
 */
export async function commitAlbumSync(plan: AlbumSyncPlan): Promise<string> {
  const dish = plan.changes.find((change) => change.key === DISH_PROGRESS_KEY);
  const written: AlbumStorageChange[] = [];
  try {
    if (dish && !dishStorage) throw new Error(i18n.t('album.dishRecordUnavailable'));
    for (const change of plan.changes) {
      if (change === dish) continue;
      localStorage.setItem(change.key, JSON.stringify(change.next));
      written.push(change);
    }
    if (dish) await dishStorage!.setItem(dish.key, JSON.stringify(dish.next));
  } catch (error) {
    for (const { key, before } of written) {
      if (before === null) localStorage.removeItem(key);
      else localStorage.setItem(key, before);
    }
    throw error;
  }

  for (const { key } of plan.changes) {
    dispatchWorkbenchProgressReload(key);
  }

  return formatAlbumSyncMessage(plan);
}

export function formatAlbumSyncMessage(plan: AlbumSyncPlan): string {
  const summaryMap = new Map(plan.summaries.map((s) => [s.tab, s.matched]));
  const missing = plan.totalMissing;
  if (missing > 0) {
    return i18n.t('album.savedWithUnmatched', {
      matched: plan.totalMatched,
      added: plan.totalAdded,
      unmatched: missing,
    });
  }
  if (plan.partial) {
    return i18n.t('album.partialSaved', {
      size: plan.completedTabs.length,
      matched: plan.totalMatched,
      added: plan.totalAdded,
    });
  }
  return i18n.t('album.saved', {
    creatures:
      (summaryMap.get('fish') ?? 0) +
      (summaryMap.get('land') ?? 0) +
      (summaryMap.get('star') ?? 0),
    crops: summaryMap.get('crop') ?? 0,
    flowers: summaryMap.get('flower') ?? 0,
    dishes: summaryMap.get('dishes') ?? 0,
  });
}

/** Direct helper for non-interactive callers/tests; refuses unconfirmed destructive removals. */
export async function saveAlbum(
  results: AlbumResults,
  overwrite: boolean,
  allowRemovals = false,
): Promise<string> {
  const plan = planAlbumSync(results, overwrite);
  if (plan.totalRemoved > 0 && !allowRemovals) {
    throw new Error(i18n.t('album.cancelled'));
  }
  return commitAlbumSync(plan);
}
