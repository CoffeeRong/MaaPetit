/** Which creatures the handbook lists, and in what order: by what they are like, and by what the player has collected */
import { indexCreatureAlbum } from '@/catalog/creatureAlbum';
import {
  creatureInArea,
  creatures,
  creatureCatalog,
  matchesCreatureQuery,
  type CreatureSeason,
  matchesCreatureSeason,
  matchesCreatureStarseaScope,
  matchesCreatureTime,
  matchesCreatureWeather,
  type Creature,
  type CreatureAreaFilter,
  type CreatureKind,
  type CreatureMatchMode,
} from '@/catalog/handbookCreatures';
import { countMarked, isMarked, matchesProgress, missingFirst, type Marked } from '@/records/marks';
import { DEFAULT_CREATURE_CONDITION_STATE, type CreatureConditionState } from './creatureConditionFilters';

export type CreatureSortMode = 'default' | 'missingFirst' | 'rankDesc' | 'priceDesc';

export interface CreatureFilters extends CreatureConditionState {
  area: CreatureAreaFilter;
  kind: 'all' | CreatureKind;
  query: string;
  progress: 'all' | 'missing' | 'owned';
  rank: string;
  habitat?: string;
  starseaScope?: string;
  matchMode?: CreatureMatchMode;
  sortBy?: CreatureSortMode;
}

export function createDefaultCreatureFilters(area: CreatureAreaFilter = 'all'): CreatureFilters {
  return {
    area,
    kind: 'all',
    query: '',
    progress: 'all',
    ...DEFAULT_CREATURE_CONDITION_STATE,
    rank: 'any',
    habitat: 'any',
    starseaScope: 'any',
    matchMode: 'pool',
    sortBy: 'default',
  };
}

export function sortCreatures(
  list: readonly Creature[],
  sortBy: CreatureSortMode,
  owned: Marked,
): Creature[] {
  if (sortBy === 'default') return [...list];
  const copy = [...list];
  copy.sort((a, b) => {
    if (sortBy === 'missingFirst') {
      const missing = missingFirst(isMarked(owned, a.id), isMarked(owned, b.id));
      if (missing !== 0) return missing;
      if (b.rank !== a.rank) return b.rank - a.rank;
      return (b.price ?? -1) - (a.price ?? -1);
    }
    if (sortBy === 'rankDesc') {
      if (b.rank !== a.rank) return b.rank - a.rank;
      if ((b.price ?? -1) !== (a.price ?? -1)) return (b.price ?? -1) - (a.price ?? -1);
      return missingFirst(isMarked(owned, a.id), isMarked(owned, b.id));
    }
    const priceDiff = (b.price ?? -1) - (a.price ?? -1);
    if (priceDiff !== 0) return priceDiff;
    return b.rank - a.rank;
  });
  return copy;
}

export function filterCreatures(
  filters: CreatureFilters,
  owned: Marked,
  allowedIds?: ReadonlySet<string>,
): Creature[] {
  const habitat = filters.habitat ?? 'any';
  const matchMode = filters.matchMode ?? 'pool';
  const sortBy = filters.sortBy ?? 'default';

  const matched = creatures.filter((creature) => {
    if (allowedIds && !allowedIds.has(creature.id)) return false;
    return creatureInArea(creature, filters.area) &&
      (filters.area !== 'starsea' || matchesCreatureStarseaScope(creature, filters.starseaScope)) &&
      (filters.kind === 'all' || creature.kind === filters.kind) &&
      (habitat === 'any' || creature.habitat === habitat) &&
      matchesProgress(filters.progress, isMarked(owned, creature.id)) &&
      matchesCreatureSeason(creature, filters.season, matchMode, filters.excludeSeasons) &&
      matchesCreatureTime(creature, filters.time, matchMode, filters.excludeTimes) &&
      matchesCreatureWeather(creature, filters.weather, matchMode, filters.excludeWeathers) &&
      (filters.rank === 'any' || String(creature.rank) === filters.rank) &&
      matchesCreatureQuery(creature, filters.query);
  });

  return sortCreatures(matched, sortBy, owned);
}

const album = indexCreatureAlbum(creatures);

/** Keep game slot numbers. Progress uses the seasonal set before any narrower search or filters. */
export function filterCreatureAlbum(visible: readonly Creature[], owned: Marked, season: CreatureSeason | null = null) {
  const catalog = creatureCatalog(season);
  const ids = new Set(visible.map((item) => item.id));
  return album.map((group) => {
    const members = group.slots.filter(({ item }) => catalog.has(item.id));
    return {
      ...group,
      total: members.length,
      collected: countMarked(owned, members.map(({ item }) => item.id)),
      slots: members.filter(({ item }) => ids.has(item.id)),
    };
  }).filter((group) => group.slots.length > 0);
}
