import { browseCreatures, changeCreatureView, creatureCollection, encounterPresets, filterCreatureAlbum, refreshCreatureView, scenarioOf, type CreatureView } from '@/records/creaturePlan';
import { emptySelection, menuChoices, replaceRow } from '@/records/handbookFilters';
import { describe, expect, it } from 'vitest';
import {
  creatureById,
  creatures,
  creatureSeasonAt,
  isCreatureAvailableInSeason,
} from '@/catalog/handbookCreatures';
import { createDefaultCreatureFilters, filterCreatures } from '@/records/creaturePlan/creatureFilters';
import { buildPlanFromFilters } from '@/records/creaturePlan/creaturePlanner';

describe('creature browsing by local season', () => {
  it('changes at local midnight in March, June, September and December, including leap years', () => {
    const seasons = ['winter', 'winter', 'spring', 'spring', 'spring', 'summer',
      'summer', 'summer', 'autumn', 'autumn', 'autumn', 'winter'];
    seasons.forEach((season, month) => {
      const start = new Date(2028, month, 1).getTime();
      expect(creatureSeasonAt(start - 1)).toBe(seasons[(month + 11) % 12]);
      expect(creatureSeasonAt(start)).toBe(season);
    });
  });

  it.each([
    ['spring', 282], ['summer', 257], ['autumn', 210], ['winter', 255],
  ] as const)('shows the available catalog for %s', (season, count) => {
    const available = creatures.filter(item => isCreatureAvailableInSeason(item, season));
    expect(available).toHaveLength(count);
    const view: CreatureView = { query: '', selection: emptySelection(), now: false, sort: 'default' };
    const result = browseCreatures(view, null, season, 'day');
    expect(result.found).toEqual(available);
    expect(result.collected).toBeNull();
    expect(result.total).toBe(count);
    expect(result.totals.category).toBe(count);
    const pinned = buildPlanFromFilters(scenarioOf(view, season, 'day'), null);
    expect(new Set(pinned.poolIds)).toEqual(new Set(available.map(item => item.id)));
  });

  it('keeps winter rain out of search, tags, weather options, the album and saved progress totals', () => {
    const marks = new Set(['41058', '41009', '41304']);
    const view: CreatureView = { query: '', selection: emptySelection(), now: false, sort: 'missingFirst' };
    const result = browseCreatures(view, marks, 'winter', 'night');
    expect(result).toMatchObject({ total: 255, collected: 1 });
    expect(result.counts.weather.has('rain')).toBe(false);
    expect(encounterPresets('weather', 'winter', result.counts.weather).map(p => [p.id, p.count])).toEqual([['clear', 245], ['snow', 255]]);
    const groups = filterCreatureAlbum(creatures, marks, 'winter');
    expect(groups.reduce((n, group) => n + group.total, 0)).toBe(255);
    expect(groups.reduce((n, group) => n + group.collected!, 0)).toBe(1);
    const rainy = creatureById.get('41058')!;
    const search = { ...view, query: rainy.names['zh-CN'] };
    expect(browseCreatures(search, marks, 'winter', 'night').found).toEqual([]);
    expect(browseCreatures(search, marks, 'summer', 'night').found).toEqual([rainy]);
    const ownedOnly = { ...view, selection: replaceRow(view.selection, 'progress', ['owned']) };
    expect(browseCreatures(ownedOnly, marks, 'winter', 'night').found.map(item => item.id)).toEqual(['41304']);
    expect(browseCreatures(ownedOnly, marks, 'summer', 'night').collected).toBe(3);
  });

  it('excludes rain in winter even without season tags, and retains snow and year-round entries', () => {
    const available = (id: string) => isCreatureAvailableInSeason(creatureById.get(id)!, 'winter');
    expect(available('41009')).toBe(false); // spring and summer
    expect(available('41058')).toBe(false); // rain with no season tags
    expect(available('44095')).toBe(false); // spring/summer and rain
    expect(available('41298')).toBe(true); // winter and snow
    expect(available('41304')).toBe(true); // any season and weather
    expect(isCreatureAvailableInSeason(creatureById.get('41058')!, 'summer')).toBe(true);
  });

  it('keeps full-catalog scenario defaults and planner targets independent of browsing', () => {
    const defaults = createDefaultCreatureFilters();
    const owned = new Set<string>();
    expect(defaults).toMatchObject({ season: 'any', weather: 'any' });
    expect(filterCreatures(defaults, owned)).toHaveLength(317);
    const targets = ['41009', '41058'];
    const plan = buildPlanFromFilters(defaults, owned, { targetIds: targets });
    expect(plan.totalCount).toBe(317);
    expect(plan.coveredTargetIds).toEqual(targets);
    expect(filterCreatures({ ...defaults, season: 'winter', weather: 'rain' }, owned)
      .some((item) => item.id === '41058')).toBe(true);
  });

  it('drops unavailable weather when the local season changes, leaving the other conditions intact', () => {
    const view: CreatureView = {
      selection: replaceRow(emptySelection(), 'time', ['night']), query: '鱼', now: false, sort: 'rankDesc',
    };
    const counts = browseCreatures(view, null, 'autumn', 'day').counts.weather;
    const choices = menuChoices(view.selection, 'weather', [...counts.keys()], encounterPresets('weather', 'autumn', counts));
    const rainy = { ...view, selection: choices.pick('rain') };
    expect(refreshCreatureView(rainy, 'autumn')).toBe(rainy);
    expect(refreshCreatureView(rainy, 'winter')).toEqual(view);
  });
});

it('counts only seasonal members in the album while keeping off-season marks for planning', () => {
  const rainy = creatureById.get('41058')!;
  const owned = new Set([rainy.id]);
  const before = creatureSeasonAt(new Date(2026, 10, 30, 23, 59).getTime());
  const after = creatureSeasonAt(new Date(2026, 11, 1).getTime());
  const autumn = creatureCollection(rainy, owned, true, before);
  const winter = creatureCollection(rainy, owned, true, after);
  expect(autumn.linkedMembers).toContain(rainy);
  expect(winter.linkedMembers).not.toContain(rainy);
  expect(winter.total).toBe(winter.linkedMembers.length);
  expect(autumn.collected).toBe(1);
  expect(winter.collected).toBe(0);
  expect(owned.has(rainy.id)).toBe(true);
  expect(creatureCollection(rainy, owned, false, null).linkedMembers).toContain(rainy);
});

describe('linked creature handbook filters', () => {
  const initial: CreatureView = { query: '', selection: emptySelection(), now: false, sort: 'default' };
  const open = (view: CreatureView) => browseCreatures(view, new Set(), 'winter', 'day', new Set());
  const choose = (view: CreatureView, key: string, ...values: string[]) =>
    changeCreatureView(view, replaceRow(view.selection, key, values), key, 'winter');

  it('counts choices after retaining a valid child, or replacing a conflicting scope', () => {
    const areas = choose(initial, 'area', 'hexia', 'starsea');
    const lake = choose(areas, 'islet', 'lakeheart');
    const result = open(lake);
    expect(result.found).toHaveLength(16);
    expect(result.singleCounts.area.get('starsea')).toBe(16);
    const elsewhere = choose(lake, 'area', 'hexia');
    expect(elsewhere.selection.tags.islet).toBeUndefined();
    expect(result.singleCounts.area.get('hexia')).toBe(open(elsewhere).found.length);
    const snow = choose(lake, 'scope', 'starsea-snow');
    expect(snow.selection.tags.islet).toBeUndefined();
    expect(open(snow).found).toHaveLength(71);
    expect(result.singleCounts.scope.get('starsea-snow')).toBe(71);
    expect(open(snow).singleCounts.islet.get('lakeheart')).toBe(16);
    expect(choose(snow, 'islet', 'lakeheart')).toEqual(lake);
  });

  it('counts seasonal exclusions and keeps planning independent of private filters', () => {
    const selection = replaceRow(emptySelection(), 'season', ['winter'], ['spring']);
    const selected = { ...initial, selection };
    expect(open(selected).found).toHaveLength(34);
    expect(open({ ...selected, selection: replaceRow(selection, 'season', ['winter'], ['autumn']) }).found).toHaveLength(56);
    const spark = choose(selected, 'spark', 'yes');
    expect(open(spark).found).toHaveLength(0);
    expect(buildPlanFromFilters(scenarioOf(spark, 'winter', 'day'), null).totalCount).toBe(255);
  });

  it('does not interpret unavailable marks as a negative answer', () => {
    const missing = choose(initial, 'spark', 'no');
    const unknown = browseCreatures(missing, null, 'winter', 'day', null);
    expect(unknown.waiting).toEqual(['spark']);
    expect(unknown.found).toEqual([]);
    expect(open(missing).found).toHaveLength(255);
    const one = new Set(['41298']);
    const marked = choose(choose(initial, 'progress', 'owned'), 'spark', 'yes');
    const result = browseCreatures(marked, one, 'winter', 'day', one);
    expect(result.found.map(item => item.id)).toEqual(['41298']);
    expect(result.total).toBe(255);
    expect(result.collected).toBe(1);
    expect(browseCreatures(choose(marked, 'spark', 'no'), one, 'winter', 'day', one).found).toHaveLength(0);
  });
});
