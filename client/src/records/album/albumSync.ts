/** 「同步万象收藏」：读到的名字是图鉴里的哪些东西，照它们该补上哪些收集标记，又有哪些可以问要不要取消 */
import i18n, { uiLanguage } from '@/i18n';
import { creatureById, creatureHandbook, creatures, findFishCreatureId } from '@/catalog/handbookCreatures';
import { cropHandbook } from '@/catalog/handbookCrops';
import { FISH_TRAD_TO_SIMP } from '@/utils/fishRarity';
import { CROP_CATALOG } from '@/catalog/cropPlantingData';
import { RECIPES, getRecipeName } from '@/catalog/recipes';
import { flowerHandbook, flowerTargets } from '@/catalog/handbookFlowers';
import { flowerKey, getFlowerIconName } from '@/catalog/flowerHybrid';
import { handbookName, localizedItemName } from '@/catalog/gameNames';
import { getFlowerDisplayName } from '@/catalog/flowerLabels';
import { recipeHandbook } from '@/records/cooking';
import { listOf, type Handbook, type MarkId, type Marks, type Things } from '@/records/marks';
import type { LivingCatalogId } from '@/catalog/livingCatalog';
import { livingCatalog, loadedItemName, loadLivingCatalogs } from '@/catalog/livingCatalogs';

export const CREATURE_TABS = ['fish', 'land', 'star'] as const;
export type CreatureTab = (typeof CREATURE_TABS)[number];
export const CREATURE_KINDS = { fish: 'fish', land: 'insect', star: 'shore' } as const;
/** 家具和服饰的页签，名字和 agent 的 album/l2/album.py 一致 */
export const FURNITURE_TABS = [
  'furniture-living', 'furniture-functional', 'furniture-interior', 'furniture-decor', 'furniture-plants',
  'furniture-outdoor', 'furniture-other',
] as const;
export const CLOTHING_TABS = [
  'clothing-one-pieces', 'clothing-tops', 'clothing-bottoms', 'clothing-socks', 'clothing-shoes',
  'clothing-accessories', 'clothing-hair', 'clothing-brows', 'clothing-eyes', 'clothing-tools',
] as const;
type LivingTab = (typeof FURNITURE_TABS)[number] | (typeof CLOTHING_TABS)[number];
/** 同步时能选的几类，和它们在万象收藏的页签。多读一页先加在这里，别处还要写什么，类型检查会说 */
const SECTIONS = {
  creature: CREATURE_TABS,
  plant: ['crop', 'flower'],
  dishes: ['dishes'],
  furniture: FURNITURE_TABS,
  clothing: CLOTHING_TABS,
} as const;
export type AlbumSectionKey = keyof typeof SECTIONS;
export type AlbumTab = (typeof SECTIONS)[AlbumSectionKey][number];
/** 每个页签读到的已收集物品 */
export type AlbumResults = Partial<Record<AlbumTab, {
  /** 标题里写的已收集数 */
  count: number;
  names: string[];
  /** 生物页中明确带 MAX 的名称下标，空名仍占一位。旧报告没有这项。 */
  radiant_indices?: number[];
  /** 原始名称下标对应的单格 JPEG。仅供人工核对，不参与匹配和收集判断。 */
  review_images?: Record<string, string>;
  /** 标题里写的总数；旧报告没有 */
  total?: number;
  /** 智能体从头到尾都读到了，数目和标题对得上。旧报告没有，当作说不准 */
  whole?: boolean;
  /** 只是玩家从中断的扫描里挑的几个名字，不是整页读到的 */
  picked?: true;
}>>;

export const ALBUM_SECTIONS: readonly { key: AlbumSectionKey; tabs: readonly AlbumTab[] }[] =
  (Object.keys(SECTIONS) as AlbumSectionKey[]).map((key) => ({ key, tabs: SECTIONS[key] }));
export const ALBUM_TABS: readonly AlbumTab[] = ALBUM_SECTIONS.flatMap(({ tabs }) => tabs);

/** 页签属于家具还是服饰；其他分类为 null */
export function livingSectionOf(tab: AlbumTab): LivingCatalogId | null {
  if (tab.startsWith('furniture-')) return 'furniture';
  return tab.startsWith('clothing-') ? 'clothing' : null;
}

/** 按扫描结果加载要用的物品表；规划同步和核对名字之前调用 */
export async function loadLivingNames(results: AlbumResults | null | undefined): Promise<void> {
  await loadLivingCatalogs((Object.keys(results ?? {}) as AlbumTab[]).map(livingSectionOf));
}

/** 默认同步的页签：生物、植物、菜肴 */
const DEFAULT_TABS: readonly AlbumTab[] = ALBUM_TABS.filter((tab) => livingSectionOf(tab) === null);

export interface AlbumSuggestion {
  tab: AlbumTab;
  index: number;
  raw: string;
  candidates: string[];
  image?: string;
  /** 本账号尚未确认的 MAX，历史更正只用于预填。 */
  prefill?: string;
}

export interface AlbumTabSummary {
  tab: AlbumTab;
  matched: number;
  expected: number;
  unmatched: string[];
  suggestions: AlbumSuggestion[];
  blankCount: number;
}

/** 收集标记分成的几组，都是一个账号的。菜品（cuisine）在它的料理记录里，其余几本图鉴的在标记的记录里（`flows/albumMarks.ts`） */
export type AlbumGroup = 'cuisine' | HandbookGroup;
export type HandbookGroup = 'creature' | 'crop' | 'flower' | LivingCatalogId;

/** 菜品以外的 */
export const inHandbook = (group: AlbumGroup): group is HandbookGroup => group !== 'cuisine';

/** 一组标记是哪本图鉴的。家具和服饰先调用 `loadLivingCatalogs` */
export function handbookOf(group: HandbookGroup): Handbook<MarkId> {
  switch (group) {
    case 'creature': return creatureHandbook;
    case 'crop': return cropHandbook;
    case 'flower': return flowerHandbook;
    default: return livingCatalog(group);
  }
}

/** 一组里能标的东西 */
export const thingsOf = (group: AlbumGroup): Things => (inHandbook(group) ? handbookOf(group) : recipeHandbook);

/** 每一组在万象收藏的哪几页。`scopes` 里放在一起的几页都读全了，才知道哪些没收集 */
const GROUPS: Readonly<Record<AlbumGroup, { scopes: readonly (readonly AlbumTab[])[] }>> = {
  creature: { scopes: CREATURE_TABS.map((tab) => [tab]) },
  crop: { scopes: [['crop']] },
  flower: { scopes: [['flower']] },
  cuisine: { scopes: [['dishes']] },
  furniture: { scopes: [FURNITURE_TABS] },
  clothing: { scopes: [CLOTHING_TABS] },
};
export const ALBUM_GROUPS = Object.keys(GROUPS) as AlbumGroup[];

/** 一页上是哪一份清单的全部（`listOf`）：每个名字都认准了，那里没标的才是没收集。扫描库存要问的只有这几份 */
const LISTS: Partial<Record<AlbumTab, string>> = {
  ...Object.fromEntries(CREATURE_TABS.map((tab) => [tab, listOf(creatureHandbook, CREATURE_KINDS[tab])])),
  crop: listOf(cropHandbook),
  flower: listOf(flowerHandbook),
};

/** 一组现在的标记，和其中可以拿来问要不要取消的（`albumMarksStore.ts`） */
export type AlbumMarks = (group: AlbumGroup) => Pick<Marks, 'marked' | 'begun'> & { askable: ReadonlySet<MarkId> };

export interface AlbumChange {
  group: AlbumGroup;
  /** 要补上的。没人标过的一组从它开始，连同照样算有的 */
  add: readonly MarkId[];
  added: number;
}

/** 图鉴里标着已收集，而游戏里那一类整个读全了、没有这些。名字用客户端的语言 */
export interface AlbumStale {
  group: AlbumGroup;
  ids: MarkId[];
  names: string[];
}

/** 已焕彩的生物不能取消收集。确认期间别的页面也可能刚刚标上。 */
export function removableMarks(stale: readonly AlbumStale[], radiant: ReadonlySet<string>,
  eligible?: (group: AlbumGroup) => ReadonlySet<MarkId>): AlbumStale[] {
  return stale.flatMap(entry => {
    const allowed = eligible?.(entry.group);
    const ids: MarkId[] = [], names: string[] = [];
    entry.ids.forEach((id, index) => {
      if ((!allowed || allowed.has(id)) && (entry.group !== 'creature' || !radiant.has(String(id)))) {
        ids.push(id);
        names.push(entry.names[index]);
      }
    });
    return ids.length ? [{ ...entry, ids, names }] : [];
  });
}

/** 写入期间又被标记的条目不能算作已取消。 */
export function removedMarks(requested: readonly AlbumStale[], remaining: (group: AlbumGroup) => ReadonlySet<MarkId>): AlbumStale[] {
  return requested.flatMap(entry => {
    const keep = remaining(entry.group);
    const ids = entry.ids.filter(id => !keep.has(id));
    if (!ids.length) return [];
    return [{ ...entry, ids, names: entry.names.filter((_, i) => !keep.has(entry.ids[i])) }];
  });
}

/** 读全了的几页，写的总数却比图鉴少：图鉴里有的东西这里没有，说不准哪些标记该取消 */
export interface AlbumUncovered {
  group: AlbumGroup;
  tabs: readonly AlbumTab[];
  total: number;
  known: number;
}

export interface AlbumSyncPlan {
  /** 要补上的 */
  changes: AlbumChange[];
  /** 已经收集过的生物也可能首次获得焕彩。单独计数，不计入新增物种。 */
  radiant?: string[];
  /**
   * 补上以后，哪几份清单（`listOf`）没标的就是没收集（true），哪几份肯定还有没标上的（false）。说不准的不在里面，照旧。
   * 有一个名字没认出来，就不能说那一页是全的：它正是没标上、却收集了的那一种
   */
  whole: Readonly<Record<string, boolean>>;
  /** 该取消的，问过再取消（`unmarkStale`） */
  stale: AlbumStale[];
  /** 有标记说不准该不该取消的几页 */
  uncovered: AlbumUncovered[];
  summaries: AlbumTabSummary[];
  completedTabs: AlbumTab[];
  totalMatched: number;
  totalAdded: number;
  totalUnmatched: number;
  totalShortfall: number;
  totalMissing: number;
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

// Only character variants found in album names.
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
  曰: '日', 膨: '嘭', 鬢: '鬓', 帯: '带',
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
  entries: readonly [string, MarkId][],
  matched: ReadonlySet<MarkId>,
): string[] {
  const name = foldVariants(normalizeName(raw));
  const nameLen = [...name].length;
  if (nameLen < 2) return [];
  const knownFish = tab === 'fish' ? findFishCreatureId(name) : undefined;
  const options = new Map<MarkId, { label: string; rank: number }>();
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

/**
 * Looks names up in a catalog: as written, with character variants and known misreadings, and at last
 * a unique name one edit away, which is `guessed`.
 */
function nameLookup(tab: AlbumTab, entries: readonly [string, MarkId][]): (raw: string) => { id: MarkId; guessed: boolean } | null {
  const byNormalized = new Map<string, MarkId>();
  // A folded name shared by distinct IDs must not fall through to fuzzy matching.
  const byVariant = new Map<string, MarkId | null>();
  const normalizedEntries: [string, MarkId][] = [];
  for (const [label, id] of entries) {
    const norm = normalizeName(label);
    if (!norm) continue;
    byNormalized.set(norm, id);
    const folded = foldVariants(norm);
    const previous = byVariant.get(folded);
    byVariant.set(folded, previous === undefined || previous === id ? id : null);
    normalizedEntries.push([norm, id]);
  }
  return (raw) => {
    const clean = normalizeName(raw);
    if (!clean) return null;
    const folded = foldVariants(clean);
    const alias = OCR_ALIASES.get(clean) ?? OCR_ALIASES.get(folded);
    const known =
      byNormalized.get(clean) ??
      (alias ? (byNormalized.get(alias) ?? byVariant.get(foldVariants(alias))) : undefined) ??
      byVariant.get(folded);
    if (known !== undefined) return known === null ? null : { id: known, guessed: false };
    let matchedId: MarkId | null | undefined;
    // Fishing lookalikes (e.g. 赤紅 → 赤魟).
    if (tab === 'fish') matchedId = findFishCreatureId(clean);
    if (matchedId === undefined && [...clean].length >= 3) {
      // Allow short names only for one extra edge letter (z香鱼), not an interior edit.
      // Include longer competing names in the same uniqueness check before accepting it.
      const edge = /^(?:[a-zA-Z](\p{Script=Han}{2,})|(\p{Script=Han}{2,})[a-zA-Z])$/u.exec(folded);
      let fuzzyMatch = edge ? byVariant.get(edge[1] ?? edge[2]) : undefined;
      for (const [candidate, candidateId] of fuzzyMatch === null ? [] : normalizedEntries) {
        if ([...candidate].length < 3 || candidateId === fuzzyMatch) continue;
        if (!isEditDistanceOne(folded, foldVariants(candidate))) continue;
        if (fuzzyMatch !== undefined) {
          fuzzyMatch = null;
          break;
        }
        fuzzyMatch = candidateId;
      }
      matchedId = fuzzyMatch;
    }
    return matchedId == null ? null : { id: matchedId, guessed: true };
  };
}

interface ResolvedTab {
  ids: MarkId[];
  radiant: string[];
  /** 智能体读全了，每个名字都认准了（不是猜的），件数也和标题一样：没读到的就是没收集 */
  whole: boolean;
  total: number;
  summary: AlbumTabSummary;
}

/** Only the agent's inline JPEG format. A report cannot direct the UI to a file or remote URL. */
function reviewImage(encoded: unknown): string | undefined {
  if (typeof encoded !== 'string' || encoded.length > 32768 || encoded.length % 4 !== 0 ||
    !encoded.startsWith('/9j/') || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)) return undefined;
  return `data:image/jpeg;base64,${encoded}`;
}

function resolveTab(
  tab: AlbumTab,
  results: AlbumResults,
  entries: readonly [string, MarkId][],
): ResolvedTab | null {
  if (!Object.prototype.hasOwnProperty.call(results, tab) || results[tab] === undefined) {
    return null;
  }
  const result = results[tab];
  if (!result || typeof result !== 'object') {
    throw new Error(i18n.t('album.invalid'));
  }
  const { names, count } = result;
  if (!Array.isArray(names) || names.some((name) => typeof name !== 'string')) {
    throw new Error(i18n.t('album.invalid'));
  }
  if (!Number.isSafeInteger(count) || count < 0) {
    throw new Error(i18n.t('album.invalid'));
  }

  const lookup = nameLookup(tab, entries);
  const ids = new Set<MarkId>();
  const indices = CREATURE_TABS.some(key => key === tab) && !result.picked && Array.isArray(result.radiant_indices)
    ? new Set(result.radiant_indices) : null;
  const radiant = new Set<string>();
  const unmatched: string[] = [];
  const missing: number[] = [];
  let blankCount = 0;
  let guessed = false;
  for (const [index, raw] of names.entries()) {
    if (!normalizeName(raw)) {
      blankCount++;
      continue;
    }
    const match = lookup(raw);
    if (match) {
      // 名称和徽标属同一格。猜测命中、重复物种或两格信号冲突时，只沿用普通收集。
      if (indices && typeof match.id === 'string') {
        if (ids.has(match.id)) radiant.delete(match.id);
        else if (!match.guessed && indices.has(index)) radiant.add(match.id);
      }
      ids.add(match.id);
      guessed ||= match.guessed;
    } else {
      unmatched.push(raw.trim());
      missing.push(index);
    }
  }

  return {
    ids: [...ids],
    radiant: [...radiant],
    whole: result.whole === true && !result.picked && !guessed && ids.size === count && names.length === count,
    total: Number.isSafeInteger(result.total) ? result.total! : 0,
    summary: {
      tab,
      matched: ids.size,
      expected: count,
      unmatched,
      suggestions: missing.map((index) => {
        const raw = names[index];
        const candidates = suggestNames(tab, raw, entries, ids);
        const image = reviewImage(result.review_images?.[index]);
        return { tab, index, raw, candidates, ...(image ? { image } : {}) };
      }),
      blankCount,
    },
  };
}

/** 生物图鉴各页收集了几种、一共几种 */
export function creatureCounts(owned: ReadonlySet<string>) {
  const counts = {} as Record<CreatureTab, { owned: number; total: number }>;
  for (const tab of CREATURE_TABS) {
    const items = creatures.filter((c) => c.kind === CREATURE_KINDS[tab]);
    counts[tab] = { owned: items.filter((c) => owned.has(c.id)).length, total: items.length };
  }
  return counts;
}

function catalogEntriesForTab(tab: AlbumTab): [string, MarkId][] {
  const living = livingSectionOf(tab);
  // 游戏的页签和图鉴的分类不是一一对应，而每边的名字都不重复，所以在整份图鉴里找
  if (living) return livingCatalog(living).items
    .filter(item => item.kind !== 'skin-tone') // 万象收藏没有肤色页
    .map((item) => [item.name, String(item.id)]);
  const own = tab as Exclude<AlbumTab, LivingTab>;
  switch (own) {
    case 'fish': case 'land': case 'star':
      return creatures.filter((c) => c.kind === CREATURE_KINDS[own]).map((c) => [c.names['zh-CN'], c.id]);
    case 'crop':
      return CROP_CATALOG.flatMap((c) => c.fruits.map((f) => [f.name, f.id] as [string, number]));
    case 'flower':
      return Array.from(flowerTargets.values()).flatMap(({ family, color }) => {
        const iconName = getFlowerIconName(family, color);
        const id = flowerKey(family, color);
        const pairs: [string, string][] = [[iconName, id]];
        if (family === 'portulaca') {
          pairs.push([iconName.replace('大花马齿苋', '马齿苋'), id]);
        }
        return pairs;
      });
    case 'dishes':
      return RECIPES.map((r) => [r.name, r.id]);
  }
}

/** 图鉴里应该在这几页上的物品。肤色没有页签，游戏里看不到收没收集 */
function itemsOnTabs(tabs: readonly AlbumTab[]): MarkId[] {
  return [...new Set(catalogEntriesForTab(tabs[0]).map(([, id]) => id))];
}

/** 物品在客户端语言里的名字 */
function itemName(group: AlbumGroup, id: MarkId): string {
  const language = uiLanguage();
  if (group === 'creature') return handbookName(creatureById.get(String(id))!.names, language);
  if (group === 'crop') {
    const fruit = CROP_CATALOG.flatMap(({ fruits }) => fruits).find((item) => item.id === id)!;
    return localizedItemName(fruit.name, undefined, language);
  }
  if (group === 'flower') {
    const { family, color } = [...flowerTargets.values()].find((item) => flowerKey(item.family, item.color) === id)!;
    return getFlowerDisplayName(family, color);
  }
  if (group === 'cuisine') return getRecipeName(RECIPES.find((recipe) => recipe.id === id)!);
  return loadedItemName(group, String(id), language);
}

/** 手动填写只接受本分类的图鉴原名。识别时的近似匹配只用来找出已经占用的条目。 */
export function albumReviewChecker(results: AlbumResults, rows: readonly AlbumSuggestion[]) {
  const tabs = new Map<AlbumTab, Map<string, MarkId>>();
  const occupied = new Set<string>();
  const key = (tab: AlbumTab, id: MarkId) => `${livingSectionOf(tab) ?? tab}:${id}`;
  const groups = new Set(rows.map(({ tab }) => livingSectionOf(tab) ?? tab));
  for (const tab of ALBUM_TABS) {
    const result = results[tab];
    if (!result || !groups.has(livingSectionOf(tab) ?? tab)) continue;
    const entries = catalogEntriesForTab(tab);
    tabs.set(tab, new Map(entries));
    const lookup = nameLookup(tab, entries);
    const pending = new Set(rows.filter(row => row.tab === tab).map(row => row.index));
    for (const [index, name] of result.names.entries()) {
      if (pending.has(index)) continue;
      const match = lookup(name);
      if (match) occupied.add(key(tab, match.id));
    }
  }

  return (inputs: ReadonlyMap<number, string>) => {
    const edits = new Map<number, Correction>();
    const errors = new Map<number, 'unknown' | 'duplicate'>();
    const used = new Map<string, number>();
    for (const [i, value] of inputs) {
      const label = value.trim();
      if (!label) continue;
      const row = rows[i];
      const id = row && tabs.get(row.tab)?.get(label);
      if (!row || id === undefined || results[row.tab]?.names[row.index] !== row.raw) {
        errors.set(i, 'unknown');
        continue;
      }
      const item = key(row.tab, id);
      const other = used.get(item);
      if (other !== undefined) {
        edits.delete(other);
        errors.set(other, 'duplicate');
      }
      if (other !== undefined || occupied.has(item)) errors.set(i, 'duplicate');
      else edits.set(i, { tab: row.tab, index: row.index, raw: row.raw, label, id });
      used.set(item, i);
    }
    const labels = new Map([...edits].map(([i, edit]) => [i, edit.label]));
    return { labels, errors, corrections: [...edits.values()] };
  };
}

type Correction = Pick<AlbumSuggestion, 'tab' | 'index' | 'raw'> & { label: string; id: MarkId };

/** 历史更正不能证明整页读全，也不能替玩家确认新的 MAX。只看确定能保存到的账号在这次同步前的标记。 */
export function correctAlbum(
  results: AlbumResults, corrections: readonly Correction[], origin: 'memory' | 'manual' | 'partial',
  prior?: { collected: ReadonlySet<string>; radiant: ReadonlySet<string> },
) {
  const updated = { ...results };
  const picked: AlbumResults = {};
  const pending: Correction[] = [];
  let applied = 0;
  for (const correction of corrections) {
    const { tab, index, raw, label, id } = correction;
    const source = updated[tab];
    if (!source || source.names[index] !== raw) continue;
    const knownMax = typeof id === 'string' && prior?.collected.has(id) && prior.radiant.has(id);
    if (origin === 'memory' && !knownMax && CREATURE_TABS.some(t => t === tab) &&
      Array.isArray(source.radiant_indices) && source.radiant_indices.includes(index)) {
      pending.push(correction);
      continue;
    }
    if (origin === 'partial') {
      const part = picked[tab] ??= { count: 0, names: [], picked: true };
      part.names.push(label);
      part.count++;
    }
    const target = source === results[tab] ? { ...source, names: [...source.names] } : source;
    target.names[index] = label;
    if (origin === 'memory') target.whole = false;
    updated[tab] = target;
    applied++;
  }
  return { updated, picked, pending, applied };
}

export function reviewRows(plan: AlbumSyncPlan, pending: readonly Correction[] = []): AlbumSuggestion[] {
  return plan.summaries.flatMap(summary => summary.suggestions.map(row => {
    const hit = pending.find(c => c.tab === row.tab && c.index === row.index && c.raw === row.raw);
    return hit ? { ...row, prefill: hit.label } : row;
  }));
}

/**
 * What an album sync will change, from what it read and the marks there are. Call `loadLivingNames(results)` first.
 *
 * What was read is added even when other names fail OCR; those are in `summaries`. A tab of which every
 * name was told without a guess, as many as its title says, settles what is not collected as well: marks
 * beyond that are `stale`, unless the title counts fewer things than the handbook has for the tab. Then some
 * have no place there, and nothing says which. The tabs of furniture and clothing do not correspond to the
 * handbook's own kinds, so there it takes all of them.
 */
export function planOfSync(results: AlbumResults, marks: AlbumMarks, alreadyRadiant: ReadonlySet<string> = new Set()): AlbumSyncPlan {
  const completedTabs = ALBUM_TABS.filter((tab) => results[tab] !== undefined);
  if (!completedTabs.length) throw new Error(i18n.t('album.empty'));

  const resolved: Partial<Record<AlbumTab, ResolvedTab>> = {};
  for (const tab of completedTabs) {
    const item = resolveTab(tab, results, catalogEntriesForTab(tab));
    if (item) resolved[tab] = item;
  }
  const summaries = completedTabs.flatMap((tab) => (resolved[tab] ? [resolved[tab].summary] : []));

  const changes: AlbumChange[] = [];
  const lists: Record<string, boolean> = {};
  const stale: AlbumStale[] = [];
  const uncovered: AlbumUncovered[] = [];
  for (const group of ALBUM_GROUPS) {
    const { scopes } = GROUPS[group];
    const present = scopes.flat().filter((tab) => resolved[tab] !== undefined);
    if (!present.length) continue;
    const read = new Set(present.flatMap((tab) => resolved[tab]!.ids));
    const whole = scopes.filter((tabs) => tabs.every((tab) => resolved[tab]?.whole)).map((tabs) => {
      const ids = itemsOnTabs(tabs);
      const total = tabs.reduce((sum, tab) => sum + resolved[tab]!.total, 0);
      return { tabs, ids, total, covered: total >= ids.length };
    });
    const { marked, begun, askable } = marks(group);
    // 没标过的花默认算有基础花色，那不是玩家标的：读全了就以读到的为准
    const settled = whole.length === scopes.length && whole.every(({ covered }) => covered);
    const old = !begun && settled ? new Set<MarkId>() : marked;
    const next = new Set([...old, ...read]);
    if (next.size > old.size) changes.push({ group, add: [...next].filter((id) => !begun || !marked.has(id)), added: next.size - old.size });
    // 只是默认算有、还没有人标过的一组，说它全在里面，默认的就都没了。玩家从中断的扫描里挑的几个名字也不是一整页
    const onlyAssumed = !begun && next.size > 0 && next.size === old.size;
    for (const tab of onlyAssumed ? [] : present) {
      const list = LISTS[tab];
      if (!list || results[tab]!.picked) continue;
      if (resolved[tab]!.whole) lists[list] = true;
      else if (itemsOnTabs([tab]).filter((id) => next.has(id)).length < resolved[tab]!.summary.expected) lists[list] = false;
    }
    const gone: MarkId[] = [];
    for (const { tabs, ids, total, covered } of whole) {
      const absent = ids.filter((id) => old.has(id) && askable.has(id) && !read.has(id));
      if (covered) gone.push(...absent);
      else if (absent.length) uncovered.push({ group, tabs, total, known: ids.length });
    }
    if (gone.length) stale.push({ group, ids: gone, names: gone.map((id) => itemName(group, id)) });
  }

  const totalUnmatched = summaries.reduce((sum, s) => sum + s.unmatched.length, 0);
  const totalShortfall = summaries.reduce((sum, s) => sum + Math.max(0, s.expected - s.matched), 0);
  const totalMissing = summaries.reduce(
    (sum, s) => sum + Math.max(s.unmatched.length, Math.max(0, s.expected - s.matched)),
    0,
  );

  return {
    changes,
    radiant: CREATURE_TABS.some(tab => Array.isArray(results[tab]?.radiant_indices) && !results[tab]?.picked)
      ? CREATURE_TABS.flatMap(tab => resolved[tab]?.radiant ?? []).filter(id => !alreadyRadiant.has(id))
      : undefined,
    whole: lists,
    stale: removableMarks(stale, alreadyRadiant),
    uncovered,
    summaries,
    completedTabs,
    totalMatched: summaries.reduce((sum, s) => sum + s.matched, 0),
    totalAdded: changes.reduce((sum, c) => sum + c.added, 0),
    totalUnmatched,
    totalShortfall,
    totalMissing,
    partial: completedTabs.length !== DEFAULT_TABS.length || completedTabs.some((tab) => !DEFAULT_TABS.includes(tab)),
  };
}

/** 没认准的名字和它们的候选。只看读到了什么，和现在标着哪些没有关系 */
export const suggestionsIn = (results: AlbumResults): AlbumSuggestion[] =>
  planOfSync(results, () => ({ marked: new Set(), begun: true, askable: new Set() })).summaries.flatMap(({ suggestions }) => suggestions);

/** 一个名字也没认出来 */
export const readNothing = ({ totalMatched, totalMissing }: AlbumSyncPlan): boolean => totalMatched === 0 && totalMissing > 0;

export function formatAlbumSyncMessage(plan: AlbumSyncPlan): string {
  const message = collectionMessage(plan);
  return plan.radiant
    ? `${message} · ${i18n.t('album.radiantAdded', { count: plan.radiant.length })}`
    : message;
}

function collectionMessage(plan: AlbumSyncPlan): string {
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
