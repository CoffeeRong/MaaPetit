import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ALBUM_TABS,
  CLOTHING_TABS,
  FURNITURE_TABS,
  livingSectionOf,
  loadLivingNames,
  planAlbumSync,
  type AlbumResults,
} from '@/utils/albumProgress';
import { clothingCatalog } from '@/utils/clothingCatalog';
import { furnitureCatalog } from '@/utils/furnitureCatalog';
import type { LivingCatalog } from '@/utils/livingCatalog';

const store = new Map<string, string>();
const idOf = (catalog: LivingCatalog, name: string) => String(catalog.items.find((item) => item.name === name)!.id);
const save = (catalog: LivingCatalog, names: string[]) =>
  store.set(catalog.progressKey, JSON.stringify(names.map((name) => idOf(catalog, name))));
const next = (results: AlbumResults, overwrite: boolean, catalog: LivingCatalog) =>
  planAlbumSync(results, overwrite).changes.find(({ key }) => key === catalog.progressKey)?.next;

beforeAll(async () => {
  await expect(async () => planAlbumSync({ 'clothing-tops': { count: 0, names: [] } }, false)).rejects.toThrow('not loaded');
  await loadLivingNames({ 'furniture-decor': { count: 0, names: [] }, 'clothing-hair': { count: 0, names: [] } });
});

beforeEach(() => {
  store.clear();
  vi.stubGlobal('localStorage', { getItem: (key: string) => store.get(key) ?? null });
});

describe('syncing furniture and clothing', () => {
  it('knows which tabs belong to which page', () => {
    expect(FURNITURE_TABS.every((tab) => livingSectionOf(tab) === 'furniture')).toBe(true);
    expect(CLOTHING_TABS.every((tab) => livingSectionOf(tab) === 'clothing')).toBe(true);
    expect(ALBUM_TABS.filter((tab) => livingSectionOf(tab) === null)).toEqual(['fish', 'land', 'star', 'crop', 'flower', 'dishes']);
  });

  it('finds a name anywhere in the catalog, with one misread character, and keeps what was ticked', () => {
    save(clothingCatalog, ['缀绿铲子']);
    const results = { 'clothing-shoes': { count: 3, names: ['膨膨杏鲍菇鞋', '小星苗玩偶鞋1', '没有这双鞋'] } };
    const plan = planAlbumSync(results, false);
    expect(plan.summaries[0]).toMatchObject({ matched: 2, expected: 3, unmatched: ['没有这双鞋'] });
    expect(next(results, false, clothingCatalog)).toEqual(
      ['缀绿铲子', '嘭嘭杏鲍菇鞋', '小星苗玩偶鞋'].map((name) => idOf(clothingCatalog, name)));
    expect(plan.partial).toBe(true);
  });

  it('knows the name the game uses for an item the catalog names differently', () => {
    const plan = planAlbumSync({ 'clothing-brows': { count: 2, names: ['三角豆眉', '三角簇眉'] } }, false);
    expect(plan.changes[0].next).toEqual(['三角豆眉', '三角眉'].map((name) => idOf(clothingCatalog, name)));
  });

  it('takes characters that look the same for one another, also when they decide what is unticked', () => {
    save(furnitureCatalog, ['向日葵茶几', '假日躺椅']);
    const results = { 'furniture-living': { count: 1, names: ['向曰葵茶几'], missing: ['假曰躺椅'] } };
    expect(next(results, true, furnitureCatalog)).toEqual([idOf(furnitureCatalog, '向日葵茶几')]);
  });

  it('unticks only what the game names as not collected, and a misread name blocks nothing', () => {
    save(furnitureCatalog, ['灿烂月亮椅', '布艺小方凳', '自然草坡']);
    const results = { 'furniture-functional': { count: 2, names: ['灿烂星双人椅', '认不出的家具'], missing: ['灿烂月亮椅', '也认不出'] } };
    expect(next(results, false, furnitureCatalog)).toHaveLength(4);
    expect(next(results, true, furnitureCatalog)).toEqual(
      ['布艺小方凳', '自然草坡', '灿烂星双人椅'].map((name) => idOf(furnitureCatalog, name)));
    expect(planAlbumSync(results, true)).toMatchObject({ totalAdded: 1, totalRemoved: 1 });
  });

  it('never takes a misread name for an item that was read as not collected', () => {
    const item = '灿烂月亮椅';
    const misread = { count: 1, names: [`${item}1`] };
    expect(planAlbumSync({ 'furniture-functional': misread }, false).totalMatched).toBe(1);
    const plan = planAlbumSync({ 'furniture-functional': { ...misread, missing: [item] } }, false);
    expect(plan.totalMatched).toBe(0);
    expect(plan.summaries[0].suggestions).toEqual([]);
  });

  it.each([
    ['z箭靶', '箭靶', 'furniture-other', furnitureCatalog],
    ['挂帘x', '挂帘', 'clothing-hair', clothingCatalog],
  ] as const)('takes %s for %s only when that was not read as not collected', (raw, item, tab, catalog) => {
    const misread = { count: 1, names: [raw] };
    expect(next({ [tab]: misread }, false, catalog)).toEqual([idOf(catalog, item)]);
    for (const overwrite of [false, true]) {
      const plan = planAlbumSync({ [tab]: { ...misread, missing: [item] } }, overwrite);
      expect(plan).toMatchObject({ totalMatched: 0, totalAdded: 0, totalUnmatched: 1 });
      expect(plan.summaries[0].suggestions.flatMap(({ candidates }) => candidates)).not.toContain(item);
    }
  });

  it('still checks the counts of the other sections when overwriting', () => {
    const results: AlbumResults = { crop: { count: 2, names: [] }, 'furniture-other': { count: 3, names: [], missing: [] } };
    expect(() => planAlbumSync(results, true)).toThrow();
    delete results.crop;
    expect(planAlbumSync(results, true).changes).toEqual([]);
  });

  it('refuses a damaged report', () => {
    const bad = { 'furniture-other': { count: 1, names: [], missing: [3] } } as unknown as AlbumResults;
    expect(() => planAlbumSync(bad, true)).toThrow();
  });
});
