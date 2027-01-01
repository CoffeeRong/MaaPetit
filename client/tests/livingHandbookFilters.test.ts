import { describe, expect, it } from 'vitest';
import { clothingCatalog } from '@/catalog/clothingCatalog';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { neighborVersionId } from '@/catalog/neighborVersion';
import { emptySelection, replaceRow, toggleTag } from '@/records/handbookFilters';
import { browseLiving, changeLivingTags } from '@/records/living';
import { inventoryOf, scanOf } from './stubs/inventory';

const tv = '络米电视购';
const box = '络米电视购盲盒';
const clothes = (selection = emptySelection()) =>
  browseLiving(clothingCatalog, selection, '', 'zh-CN', 'default', null, null, null);

describe('linked handbook filters', () => {
  it('preserves positive and negative details only while their exact source remains selected', () => {
    const groups = replaceRow(emptySelection(), 'wayGroup', [tv, 'glenn']);
    const selected = replaceRow(groups, 'way', [box], ['glenn']);
    const keep = changeLivingTags(clothingCatalog, toggleTag(selected, 'wayGroup', 'glenn'), 'wayGroup');
    expect(keep.tags.way).toEqual({ include: [box], exclude: [] });
    expect(clothes(keep).found).toHaveLength(29);
    const other = changeLivingTags(clothingCatalog, toggleTag(selected, 'wayGroup', tv), 'wayGroup');
    expect(other.tags.way).toEqual({ include: [], exclude: ['glenn'] });
    expect(changeLivingTags(clothingCatalog, replaceRow(selected, 'wayGroup'), 'wayGroup').tags.way).toBeUndefined();
    const inverse = replaceRow(groups, 'way', [], [box]);
    const justTV = changeLivingTags(clothingCatalog, toggleTag(inverse, 'wayGroup', 'glenn'), 'wayGroup');
    expect(clothes(justTV).found).toHaveLength(143);
  });

  it('keeps the counts of retained source and type details aligned with the next single choice', () => {
    const groups = replaceRow(emptySelection(), 'wayGroup', [tv, 'glenn']);
    const choice = replaceRow(groups, 'way', [box]);
    const result = clothes(choice);
    expect(result.singleCounts.wayGroup.get(tv)).toBe(29);
    expect(result.counts.wayGroup.get(tv)).toBe(29);
    expect(result.singleCounts.wayGroup.get('glenn')).toBe(clothes(replaceRow(emptySelection(), 'wayGroup', ['glenn'])).found.length);
    const selected = replaceRow(replaceRow(emptySelection(), 'kind', ['footwear']), 'sub', ['靴子']);
    const shoes = clothes(selected);
    expect(shoes.singleCounts.kind.get('footwear')).toBe(20);
    expect(shoes.singleCounts.category.get('wear')).toBe(20);
    expect(shoes.totals.category).toBe(20);
    expect(clothes(replaceRow(selected, 'category', ['wear'])).totals.category).toBe(20);
    expect(shoes.found).toHaveLength(20);
  });

  it('retains independent filters when the category is removed, and limits subtypes after a switch', () => {
    const seats = replaceRow(replaceRow(emptySelection(), 'kind', ['seating']), 'sub', ['单人椅']);
    const category = replaceRow(seats, 'category', ['基础家具']);
    expect(changeLivingTags(furnitureCatalog, replaceRow(category, 'category'), 'category')).toEqual(seats);
    const different = changeLivingTags(furnitureCatalog, replaceRow(category, 'category', ['绿植']), 'category');
    expect(different.tags).toEqual({ category: { include: ['绿植'], exclude: [] } });
    expect(changeLivingTags(furnitureCatalog, replaceRow(seats, 'kind'), 'kind').tags.sub).toBeUndefined();
  });

  it('counts outfits by their neighbor version when predicting a change to size or neighbor only', () => {
    const coat = clothingCatalog.items.find(item => item.neighbor)!;
    const inventory = inventoryOf({ [neighborVersionId(coat.id)]: [1] }, { looks: { clothing: scanOf() } });
    const bag = replaceRow(emptySelection(), 'bag', ['yes']);
    const filtered = (s: typeof bag) => browseLiving(clothingCatalog, s, '', 'zh-CN', 'default', null, inventory, null);
    expect(filtered(bag).found).toHaveLength(0);
    expect(filtered(bag).counts.neighbor.get('yes')).toBe(1);
    const excluded = toggleTag(bag, 'neighbor', 'yes', true);
    expect(filtered(excluded).singleCounts.size.get('small')).toBe(1);
    const chosen = changeLivingTags(clothingCatalog, toggleTag(excluded, 'size', 'small'), 'size');
    expect(chosen.tags.neighbor).toBeUndefined();
    expect(filtered(chosen).found).toEqual([coat]);
  });

  it('keeps null distinct from a read, empty account throughout the filter and result', () => {
    const choice = replaceRow(emptySelection(), 'wish', ['yes']);
    const pending = clothes(choice);
    expect(pending.waiting).toEqual(['wish']);
    expect(pending.found).toHaveLength(0);
    const empty = browseLiving(clothingCatalog, choice, '', 'zh-CN', 'default', null, null, new Set());
    expect(empty.waiting).toEqual([]);
    expect(empty.found).toHaveLength(0);
    expect(clothes().found).toHaveLength(clothingCatalog.items.length);
  });

  it('never recounts a retained detail while waiting for an absent or unscanned backpack', () => {
    const source = replaceRow(replaceRow(emptySelection(), 'wayGroup', [tv]), 'way', [box]);
    const selected = replaceRow(source, 'bag', ['yes']);
    const read = (inventory: ReturnType<typeof inventoryOf> | null) =>
      browseLiving(clothingCatalog, selected, '', 'zh-CN', 'default', null, inventory, null);
    for (const result of [read(null), read(inventoryOf())]) {
      expect(result.waiting).toEqual(['bag']);
      expect(result.found).toHaveLength(0);
      expect(result.singleCounts.wayGroup.get(tv)).toBe(0);
    }
    const scanned = read(inventoryOf({}, { looks: { clothing: scanOf() } }));
    expect(scanned.waiting).toEqual([]);
    expect(scanned.found).toHaveLength(0);
  });
});
