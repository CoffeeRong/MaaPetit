import {
  creatures, creatureAreas, creatureCatalog, creatureKinds, creatureTags, creatureTimes, creatureWeathers,
  matchesCreatureQuery, matchesCreatureTime, creatureWeathersInSeason, type CreatureSeason,
} from '@/catalog/handbookCreatures';
import { isletsForCreature } from '@/catalog/handbookStarsea';
import { creatureGiftReactions, handbookReactions } from '@/catalog/giftReactions';
import { browse, limitChildren, oneOf, progressOf, replaceRow, type Selection } from '@/records/handbookFilters';
import { countMarked, isMarked, type Marked } from '@/records/marks';
import { createDefaultCreatureFilters, sortCreatures, type CreatureSortMode } from './creatureFilters';

export interface CreatureView {
  selection: Selection;
  now: boolean;
  query: string;
  sort: CreatureSortMode;
}
const children = { category: ['habitat'], area: ['scope', 'islet'] };
const facts = new Map(creatures.map(item => [item, {
  ...creatureTags(item), islet: isletsForCreature(item.id).map(islet => islet.id),
}]));
export function changeCreatureView(view: CreatureView, selection: Selection, key: string, season: CreatureSeason, removing = false) {
  if (key === 'category' && (!removing || selection.tags.category?.include.length)) {
    const rows = [...creatureCatalog(season).values()].map(item => facts.get(item)!);
    selection = limitChildren(selection, key, children, rows);
  }
  if (key === 'area' && !selection.tags.area?.include.includes('starsea')) {
    selection = replaceRow(replaceRow(selection, 'scope'), 'islet');
  }
  if (key === 'scope') selection = replaceRow(selection, 'islet');
  if (key === 'islet') selection = replaceRow(selection, 'scope');
  return { ...view, selection };
}

/** 换季后只清理已不存在的出没条件，保留搜索、个人进度和其余选择。 */
export function refreshCreatureView(view: CreatureView, season: CreatureSeason): CreatureView {
  let { selection } = view;
  const rows = [...creatureCatalog(season).values()].map(item => facts.get(item)!);
  for (const field of ['weather', 'set', 'habitat', 'scope', 'islet'] as const) {
    const choice = selection.tags[field];
    if (!choice) continue;
    const allowed = new Set<string>(rows.flatMap(row => row[field]));
    const include = choice.include.filter(id => allowed.has(id));
    const exclude = choice.exclude.filter(id => allowed.has(id));
    if (include.length === choice.include.length && exclude.length === choice.exclude.length) continue;
    // 快捷的「雨天可遇」同时选中了不限天气的生物。换季时不能把它变成「普通天气」。
    const lostWeather = field === 'weather' && include.length < choice.include.length;
    selection = replaceRow(selection, field, lostWeather ? [] : include, exclude);
  }
  return selection === view.selection ? view : { ...view, selection };
}

export function browseCreatures(view: CreatureView, owned: Marked, season: CreatureSeason, time: string, radiant: Marked = null) {
  const { selection, now, query, sort } = view;
  const catalog = creatureCatalog(season);
  const rows = sortCreatures([...catalog.values()], sort, owned).map(item => ({
    item,
    tags: {
      ...facts.get(item)!, progress: progressOf(isMarked(owned, item.id)),
      spark: radiant ? [radiant.has(item.id) ? 'yes' : 'no'] : undefined,
    },
    gifts: handbookReactions(item, id => creatureGiftReactions(item, id)),
  }));
  const run = (s: Selection) => browse(rows, s, item =>
    (!query || matchesCreatureQuery(item, query)) && (!now || matchesCreatureTime(item, time)), children);
  const result = run(selection);
  // 星区、星屿互相替换。单选星海探索会保留现有细分，其余地区清空细分。
  const peer = selection.tags.scope ? 'scope' : selection.tags.islet ? 'islet' : null;
  if (peer && !result.waiting?.length) {
    const other = peer === 'scope' ? 'islet' : 'scope';
    const unlinked = run(replaceRow(selection, peer));
    result.counts[other] = unlinked.counts[other];
    result.singleCounts[other] = unlinked.singleCounts[other];
    const onlyStarsea = oneOf(selection, 'area') === 'starsea' && !selection.tags.area?.exclude.length;
    const starseaCount = onlyStarsea ? result.found.length : run(replaceRow(selection, 'area', ['starsea'])).found.length;
    const area = new Map(result.singleCounts.area);
    area.set('starsea', starseaCount);
    result.singleCounts.area = area;
  }
  return { ...result, total: catalog.size, collected: countMarked(owned, [...catalog.keys()]) };
}

/** 每种生物只有一个时段标签、一个天气标签。可遇种数来自不重叠的各档。 */
export function encounterPresets(key: 'time' | 'weather', season: CreatureSeason, counts: ReadonlyMap<string, number>) {
  const values = key === 'time' ? creatureTimes : creatureWeathersInSeason(season);
  return values.map(id => {
    const include = id === 'clear' ? ['all'] : ['all', id];
    const count = include.reduce((n, tag) => n + (counts.get(tag) ?? 0), 0);
    return { id, include, count };
  });
}

/** 方案记录实际出没情景。图鉴中的限定、反选、品质、友邻和个人进度都不能排除潜在的其他收获。 */
export function scenarioOf(view: CreatureView, season: CreatureSeason, time: string) {
  const s = view.selection;
  const single = (key: string, values: readonly string[]) => {
    const chosen = s.tags[key]?.include.filter(v => values.includes(v)) ?? [];
    return chosen.length === 1 ? chosen[0] : 'any';
  };
  const area = creatureAreas.find(a => a === oneOf(s, 'area')) ?? 'all';
  const availableWeather = creatureWeathersInSeason(season);
  const weather = single('weather', availableWeather);
  return {
    ...createDefaultCreatureFilters(area),
    kind: creatureKinds.find(k => k === oneOf(s, 'category')) ?? 'all' as const,
    starseaScope: oneOf(s, 'scope') ?? 'any',
    habitat: oneOf(s, 'habitat') ?? 'any',
    season,
    excludeWeathers: creatureWeathers.filter(weather => !availableWeather.includes(weather)),
    time: view.now ? time : single('time', creatureTimes),
    weather: weather === 'any' && oneOf(s, 'weather') === 'all' ? 'clear' : weather,
  };
}
