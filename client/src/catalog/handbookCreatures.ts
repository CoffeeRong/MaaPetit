import { uiLanguage } from '@/i18n';
import data from '@/data/handbook/creatures.json';
import { handbookName, matchesHandbookQuery, type HandbookNames } from './gameNames';
import { normalizeFishLookupName } from '@/utils/fishRarity';

export type CreatureKind = 'fish' | 'shore' | 'insect';
export type CreatureArea = 'hexia' | 'tafa' | 'starsea';
export type CreatureAreaFilter = 'all' | CreatureArea;
export type CreatureMatchMode = 'pool' | 'exclusive';
export type CreatureStarseaScope = 'any' | 'starsea-hexia' | 'starsea-tafa' | 'starsea-snow' | 'starsea';
export type CreatureConditionDimension = 'season' | 'time' | 'weather';

export interface CreatureExclusions {
  excludeSeasons?: readonly string[];
  excludeTimes?: readonly string[];
  excludeWeathers?: readonly string[];
}

export interface Creature {
  id: string;
  kind: CreatureKind;
  names: HandbookNames;
  description: HandbookNames;
  highlights: string[];
  sources: string[];
  habitat: string;
  where: string;
  time: string;
  weather: string;
  seasons: string[];
  rank: number;
  price: number | null;
  size: number[] | null;
  set: string | null;
  regions: string[];
}

export const creatures: readonly Creature[] = data.creatures as readonly Creature[];
export const creatureById = new Map(creatures.map((item) => [item.id, item]));
/** What can be marked as collected, and what the record of the marks calls it (`records/marks/handbookMarks.ts`) */
export const creatureHandbook = { id: 'creature', ids: new Set(creatureById.keys()) };
// A radiant catch has the same ID as the base creature, but is recorded separately.
export const creatureRadiantHandbook = { id: 'creatureRadiant', ids: creatureHandbook.ids };
const creatureByZhName = new Map(creatures.map((item) => [item.names['zh-CN'], item]));

/**
 * Display name of a creature recorded by Chinese name (stats ledgers store OCR'd Chinese names).
 * Normalizes traditional/OCR fish variants, then follows the UI language (official Vietnamese names,
 * English fallback). Unknown names are returned unchanged.
 */
export function localizedCreatureName(zhName: string, language: string): string {
  const lang = uiLanguage(language);
  if (lang.toLowerCase().startsWith('zh')) return zhName;
  const creature = creatureByZhName.get(zhName.trim()) ?? creatureByZhName.get(normalizeFishLookupName(zhName));
  return creature ? handbookName(creature.names, lang) : zhName;
}
/** What the game has of each. A creature with `time` or `weather` 'all', or without a season, does not mind */
export const creatureSeasons = ['spring', 'summer', 'autumn', 'winter'] as const;
export type CreatureSeason = (typeof creatureSeasons)[number];
export const creatureTimes = ['day', 'night'] as const;
export const creatureWeathers = ['clear', 'rain', 'snow'] as const;
export const creatureSets = new Map(data.sets.map((set) => [set.id, set]));
export const creatureKinds: readonly CreatureKind[] = ['fish', 'shore', 'insect'];
export const creatureAreas: readonly CreatureArea[] = ['hexia', 'tafa', 'starsea'];
export const creatureAreaFilters: readonly CreatureAreaFilter[] = ['all', 'hexia', 'tafa', 'starsea'];
export const creatureStarseaScopes: readonly CreatureStarseaScope[] = [
  'any',
  'starsea-hexia',
  'starsea-tafa',
  'starsea-snow',
  'starsea',
];

const HABITAT_ORDER: readonly string[] = [
  'sea',
  'river',
  'highlake',
  'lowlake',
  'waterfall',
  'intertidal',
  'air',
  'trees',
  'meadow',
  'flowers',
  'bushland',
  'ore',
  'crop',
  'cliff',
];

function sortHabitats(values: Iterable<string>): string[] {
  const rank = new Map(HABITAT_ORDER.map((value, index) => [value, index]));
  return [...new Set(values)].sort((a, b) => {
    const ra = rank.get(a) ?? HABITAT_ORDER.length;
    const rb = rank.get(b) ?? HABITAT_ORDER.length;
    return ra !== rb ? ra - rb : a.localeCompare(b);
  });
}

/**
 * 钓鱼统计里的鱼名 -> 生物手册鱼类条目 id。
 *
 * 统计账本记录的是 OCR 识别出的鱼名（可能有繁简/形近字变体），先按品质目录的
 * `normalizeFishLookupName` 归一，再对齐手册里 `kind === 'fish'` 条目的中文名。
 */
const fishCreatureIdByCanonicalName = new Map<string, string>();
for (const creature of creatures) {
  if (creature.kind !== 'fish') continue;
  const canonical = normalizeFishLookupName(creature.names['zh-CN']);
  if (canonical) fishCreatureIdByCanonicalName.set(canonical, creature.id);
}

/** 查找统计鱼名对应的生物手册条目 id；未收录时返回 undefined。 */
export function findFishCreatureId(name: string): string | undefined {
  const trimmed = name?.trim();
  if (!trimmed) return undefined;
  return fishCreatureIdByCanonicalName.get(normalizeFishLookupName(trimmed))
    ?? fishCreatureIdByCanonicalName.get(trimmed);
}

export const creatureHabitats: readonly string[] = sortHabitats(creatures.map((item) => item.habitat));

const habitatsByKind: Record<'all' | CreatureKind, readonly string[]> = {
  all: creatureHabitats,
  fish: sortHabitats(creatures.filter((item) => item.kind === 'fish').map((item) => item.habitat)),
  shore: sortHabitats(creatures.filter((item) => item.kind === 'shore').map((item) => item.habitat)),
  insect: sortHabitats(creatures.filter((item) => item.kind === 'insect').map((item) => item.habitat)),
};

export function getHabitatsForKind(kind: 'all' | CreatureKind): readonly string[] {
  return habitatsByKind[kind];
}

export function creatureInArea(creature: Creature, area: CreatureAreaFilter): boolean {
  if (area === 'all') return true;
  if (area === 'starsea') return creature.where.startsWith('starsea') || creature.regions.length > 0;
  return creature.where === 'home' || creature.where === area;
}

export function matchesCreatureStarseaScope(creature: Creature, scope: string | undefined): boolean {
  if (!scope || scope === 'any') return true;
  if (scope === 'starsea-hexia') return creature.where === 'starsea-hexia' || creature.regions.includes('hexia-h83');
  if (scope === 'starsea-tafa') return creature.where === 'starsea-tafa' || creature.regions.includes('taffeh-t31');
  if (scope === 'starsea-snow') return creature.where === 'starsea-snow' || creature.regions.includes('hexia-h84');
  return creature.where === scope;
}

export function resolveAllowedConditionValues(
  selected: string,
  excluded: readonly string[] | undefined,
  concreteValues: readonly string[],
): string[] {
  const excludedSet = new Set(excluded ?? []);
  const base = selected === 'any' ? concreteValues : [selected];
  return base.filter((item) => !excludedSet.has(item));
}

export function toggleExcludedConditionValue(
  current: readonly string[] | undefined,
  value: string,
  concreteValues: readonly string[],
): string[] {
  const next = new Set(current ?? []);
  if (next.has(value)) next.delete(value);
  else if (concreteValues.includes(value)) next.add(value);
  return concreteValues.filter((item) => next.has(item));
}

export function matchesCreatureSeason(
  creature: Creature,
  season: string,
  matchMode: CreatureMatchMode = 'pool',
  excludedSeasons?: readonly string[],
): boolean {
  const allowed = resolveAllowedConditionValues(season, excludedSeasons, creatureSeasons);
  if (allowed.length === 0) return false;
  if (season !== 'any') {
    if (matchMode === 'exclusive') return creature.seasons.includes(season);
    return !creature.seasons.length || creature.seasons.includes(season);
  }
  if (allowed.length === creatureSeasons.length) return true;
  if (!creature.seasons.length) return true;
  return creature.seasons.some((item) => allowed.includes(item));
}

export function matchesCreatureTime(
  creature: Creature,
  time: string,
  matchMode: CreatureMatchMode = 'pool',
  excludedTimes?: readonly string[],
): boolean {
  const allowed = resolveAllowedConditionValues(time, excludedTimes, creatureTimes);
  if (allowed.length === 0) return false;
  if (time !== 'any') {
    if (matchMode === 'exclusive') return creature.time === time;
    return creature.time === 'all' || creature.time === time;
  }
  if (allowed.length === creatureTimes.length) return true;
  if (creature.time === 'all') return true;
  return allowed.includes(creature.time);
}

export function matchesCreatureWeather(
  creature: Creature,
  weather: string,
  matchMode: CreatureMatchMode = 'pool',
  excludedWeathers?: readonly string[],
): boolean {
  const allowed = resolveAllowedConditionValues(weather, excludedWeathers, creatureWeathers);
  if (allowed.length === 0) return false;
  if (weather !== 'any') {
    if (weather === 'clear') return creature.weather === 'all' || creature.weather === 'clear';
    if (matchMode === 'exclusive') return creature.weather === weather;
    return creature.weather === 'all' || creature.weather === weather;
  }
  if (allowed.length === creatureWeathers.length) return true;
  if (creature.weather === 'all') return true;
  return allowed.includes(creature.weather);
}

/** The handbook follows the local calendar, independently of the server's day/night clock. */
export function creatureSeasonAt(ms: number): CreatureSeason {
  const month = new Date(ms).getMonth() + 1;
  if (month >= 3 && month <= 5) return 'spring';
  if (month >= 6 && month <= 8) return 'summer';
  if (month >= 9 && month <= 11) return 'autumn';
  return 'winter';
}

export function isCreatureAvailableInSeason(creature: Creature, season: CreatureSeason): boolean {
  return matchesCreatureSeason(creature, season) && !(season === 'winter' && creature.weather === 'rain');
}

// Visibility belongs to the season, never to a saved mark. Preserve the original items and album IDs.
const seasonalCatalogs = new Map(creatureSeasons.map(season => [
  season, new Map(creatures.filter(item => isCreatureAvailableInSeason(item, season)).map(item => [item.id, item])),
]));

/** Browsing uses the local season. A cross-season plan can still refer to the complete catalog. */
export function creatureCatalog(season: CreatureSeason | null): ReadonlyMap<string, Creature> {
  return season === null ? creatureById : seasonalCatalogs.get(season)!;
}

export function creatureWeathersInSeason(season: CreatureSeason) {
  const weathers = new Set([...creatureCatalog(season).values()].map(item => item.weather));
  return creatureWeathers.filter(weather => weather === 'clear' || weathers.has(weather));
}

export function matchesCreatureQuery(creature: Creature, query: string) {
  const setName = creature.set ? creatureSets.get(creature.set)?.names : undefined;
  return matchesHandbookQuery(query, ...Object.values(creature.names), ...Object.values(setName ?? {}));
}

/** 图鉴标注按原文匹配。全年的覆盖四季，也保留单独的全年标签。 */
export function creatureTags(item: Creature) {
  return {
    category: [item.kind], set: item.set ? [item.set] : [], quality: [String(item.rank)], time: [item.time],
    weather: [item.weather], season: item.seasons.length ? item.seasons : ['yearRound', ...creatureSeasons],
    area: creatureAreas.filter(area => creatureInArea(item, area)), habitat: [item.habitat],
    scope: creatureInArea(item, 'starsea') ? creatureStarseaScopes.filter(scope =>
      scope !== 'any' && matchesCreatureStarseaScope(item, scope)) : [],
  };
}
