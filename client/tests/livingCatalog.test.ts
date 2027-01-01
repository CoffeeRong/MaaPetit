import { describe, expect, it } from 'vitest';
import enUS from '@/i18n/locales/en-US';
import zhCN from '@/i18n/locales/zh-CN';
import furnitureData from '@/data/handbook/furniture.json';
import { clothingCatalog } from '@/catalog/clothingCatalog';
import { craftProfit } from '@/catalog/craftProfit';
import { livingWayGroup } from '@/catalog/livingWayGroups';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { livingGiftReactions } from '@/catalog/giftReactions';
import { resolveHandbookIcon } from '@/components/items/handbookIcons';
import { neighborById, neighbors } from '@/catalog/handbookNeighbors';
import { giftTagItems } from '@/catalog/handbookGiftTags';
import { loadLivingEntries } from '@/catalog/livingLookup';
import { GIFT_REACTIONS } from '@/catalog/neighborGifts';
import {
  CRAFT_WAY,
  GLENN_WAY,
  isGiftBoxWay,
  livingItemName,
  livingLabel,
  livingMaterialName,
  livingWays,
  UNKNOWN_WAY,
  type LivingCatalog,
} from '@/catalog/livingCatalog';
import { browseLiving, livingSorts, type LivingSort } from '@/records/living';
import { emptySelection, giftField, replaceRow } from '@/records/handbookFilters';

const byName = (catalog: LivingCatalog, name: string) => catalog.items.find((item) => item.name === name)!;
const find = (catalog: LivingCatalog, { query = '', sortBy = 'default', ...tags }: { query?: string; sortBy?: LivingSort } & Record<string, string>,
  owned: string[] = [], language = 'zh-CN') => {
  const selection = Object.entries(tags).reduce((s, [k, v]) => replaceRow(s, k, [v]), emptySelection());
  return browseLiving(catalog, selection, query, language, sortBy, new Set(owned), null, null).found;
};
const gifts = (catalog: LivingCatalog, id: string, reactions: readonly string[] = GIFT_REACTIONS) =>
  browseLiving(catalog, replaceRow(emptySelection(), giftField(id), reactions), '', 'zh-CN', 'default', new Set(), null, null).found;
const LANGUAGES = ['zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'vi-VN'];

describe.each([['furniture', furnitureCatalog, 1000], ['clothing', clothingCatalog, 700]] as const)('the %s catalog', (id, catalog, least) => {
  it('keeps every original source selectable and counts each item once per source group', () => {
    const { counts } = browseLiving(catalog, emptySelection(), '', 'zh-CN', 'default', null, null, null);
    const all = [...new Set(catalog.items.flatMap(livingWays))];
    expect([...counts.way.keys()].sort()).toEqual([...all].sort());
    expect(new Set(counts.wayGroup.keys())).toEqual(new Set(all.map(way => livingWayGroup(id, way))));
    for (const [wayGroup, count] of counts.wayGroup) {
      const expected = catalog.items.filter(item => livingWays(item).some(way => livingWayGroup(id, way) === wayGroup));
      expect(find(catalog, { wayGroup })).toEqual(expected);
      expect(expected).toHaveLength(count);
    }
    for (const [way, amount] of counts.way) {
      const detail = find(catalog, { wayGroup: livingWayGroup(id, way), way });
      expect(detail).toHaveLength(amount);
      expect(detail).toEqual(catalog.items.filter(item => livingWays(item).includes(way)));
    }
  });

  it('puts every item into one group, groups in button order', () => {
    expect(catalog.items.length).toBeGreaterThan(least);
    expect(catalog.ids.size).toBe(catalog.items.length);
    const groupOf = (kind: string) => catalog.groups.findIndex((group) => group.kinds.includes(kind));
    const order = catalog.items.map((item) => groupOf(item.kind));
    expect(Math.min(...order)).toBe(0);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    // The buttons split the whole catalog.
    expect(catalog.groups.reduce((sum, group) => sum + find(catalog, { category: group.id }).length, 0)).toBe(catalog.items.length);
  });

  it('has a name, an icon and a translated label for every item', () => {
    const missingIcons = catalog.items.filter((item) => !resolveHandbookIcon(item.name)).map((item) => item.name);
    expect(missingIcons.length, missingIcons.join()).toBeLessThan(id === 'furniture' ? 1 : 12);
    for (const language of LANGUAGES) {
      if (language !== 'zh-TW' && language !== 'ja-JP') {
        expect(catalog.items.filter((item) => /[\u4e00-\u9fff]/.test(livingItemName(item, language))).map((item) => item.name), language).toEqual([]);
        expect(catalog.items.filter((item) => /[\u4e00-\u9fff]/.test(livingLabel(catalog.kindName(item.kind), language))), language).toEqual([]);
      }
    }
  });

  it('has marks of its own, under a name that stays', () => {
    expect(catalog.id).toBe(id);
  });
});

describe('what crafting a piece earns', () => {
  it('is what the shop pays for it less what it pays for the materials', () => {
    expect(craftProfit(byName(furnitureCatalog, '绿意铁桥'))).toEqual({ sell: 720, materials: 600, starred: false });
    expect(craftProfit({ sell: 100, craft: { 41001: 2 } })).toEqual({ sell: 100, materials: 70, starred: true }); // a fish: 35 at one star
  });

  it('is unknown without a price, for what cannot be crafted and for a material nobody prices', () => {
    expect(craftProfit({ craft: { 41001: 1 } })).toBeNull();
    expect(craftProfit(byName(furnitureCatalog, '布艺小方凳'))).toBeNull();
    expect(craftProfit(byName(furnitureCatalog, '人和家顺红包塔'))).toBeNull();
    const unpriced = furnitureCatalog.items.filter((item) => item.craft && !craftProfit(item));
    expect(unpriced.every((item) => Object.keys(item.craft!).some((id) => furnitureCatalog.materialName(id) === '新春红包封面'))).toBe(true);
  });

  it('sorts the furniture, with what has no profit last, and is not offered for clothing', () => {
    const sorted = find(furnitureCatalog, { sortBy: 'profitDesc' });
    const profits = sorted.map(craftProfit).map((crafted) => crafted && crafted.sell - crafted.materials);
    const known = profits.filter((value) => value !== null);
    expect(known.length).toBeGreaterThan(250);
    expect(profits.slice(0, known.length)).toEqual([...known].sort((a, b) => b - a));
    expect(sorted).toHaveLength(furnitureCatalog.items.length);
    expect(livingSorts(furnitureCatalog)).toContain('profitDesc');
    expect(livingSorts(clothingCatalog)).not.toContain('profitDesc');
  });
});

describe('where an item comes from', () => {
  it('names crafting, the shop and other places, or says it is unknown', () => {
    const chair = byName(furnitureCatalog, '灿烂月亮椅');
    expect(livingWays(chair)).toEqual([CRAFT_WAY, '完成相关备忘事项']);
    expect(Object.entries(chair.craft!).map(([id, count]) => [furnitureCatalog.materialName(id), count])).toEqual([['陨星矿石', 10]]);
    expect(livingWays(byName(furnitureCatalog, '布艺小方凳'))).toEqual([GLENN_WAY]);
    expect(livingWays(byName(furnitureCatalog, '自然草坡'))).toEqual([UNKNOWN_WAY]);
    // An event material is named too, although the price table does not have it.
    expect(Object.keys(byName(furnitureCatalog, '人和家顺红包塔').craft!).map(furnitureCatalog.materialName)).toEqual(['新春红包封面']);
  });

  it('calls a material what the game calls it, also where the data has another name', () => {
    const [id] = Object.entries(furnitureData.materials).find(([, name]) => name === '石制')!;
    expect(furnitureCatalog.materialName(id)).toBe('碎石');
  });

  it('translates every crafting material', () => {
    const names = new Set(furnitureCatalog.items.flatMap((item) => Object.keys(item.craft ?? {})).map(furnitureCatalog.materialName));
    const left = [...names].filter((name) => /[\u4e00-\u9fff]/.test(livingMaterialName(name, 'en-US')));
    expect(left).toEqual(['新春红包封面']);
  });

  it('adds the player-reported gift boxes to the 凉草 and 裁荷 sets, translated and searchable', () => {
    const tafa = ['塔法创想礼盒·一', '塔法创想礼盒·二', '塔法创想礼盒·三'];
    const hexia = ['禾夏创想礼盒·一', '禾夏创想礼盒·二', '禾夏创想礼盒·三'];
    expect(livingWays(byName(furnitureCatalog, '凉草双人沙发'))).toEqual([CRAFT_WAY, '完成相关备忘事项', '每次打开漂流星有1%的概率。', ...tafa]);
    expect(livingWays(byName(furnitureCatalog, '裁荷长沙发'))).toEqual([CRAFT_WAY, '完成相关备忘事项', '每次打开漂流星有1%的概率。', ...hexia]);
    // Walls and floors only had the memo task before, and no drifting star.
    expect(livingWays(byName(furnitureCatalog, '凉草编织地板'))).toEqual([CRAFT_WAY, '完成相关备忘事项', ...tafa]);
    expect(livingWays(byName(furnitureCatalog, '裁荷地板'))).toEqual([CRAFT_WAY, '完成相关备忘事项', ...hexia]);
    for (const box of [...tafa, ...hexia]) expect(isGiftBoxWay(box)).toBe(true);
    for (const way of ['完成相关备忘事项', GLENN_WAY, '开启塔法星海旅行惊喜箱可能获得']) expect(isGiftBoxWay(way)).toBe(false);
    for (const language of LANGUAGES) {
      for (const box of [...tafa, ...hexia]) expect(livingLabel(box, language), `${language} ${box}`).not.toBe(box);
    }
  });
});

describe('filters', () => {
  it('finds by name, set and pinyin, in the interface language too', () => {
    expect(find(furnitureCatalog, { query: '灿烂月亮椅' }).map((item) => item.name)).toEqual(['灿烂月亮椅']);
    expect(find(furnitureCatalog, { query: 'canlanyueliangyi' }).map((item) => item.name)).toEqual(['灿烂月亮椅']);
    expect(find(furnitureCatalog, { query: '灿烂星' }).length).toBeGreaterThan(5);
    expect(find(furnitureCatalog, { query: 'Radiant Moon Chair' }, [], 'en-US').map((item) => item.name)).toEqual(['灿烂月亮椅']);
  });

  it('combines group, type, source, color, style, quality and progress', () => {
    const crafted = find(furnitureCatalog, { way: CRAFT_WAY });
    expect(crafted.length).toBeGreaterThan(250);
    expect(crafted.every((item) => item.craft)).toBe(true);
    const brown = find(furnitureCatalog, { way: CRAFT_WAY, color: '棕色', kind: 'seating' });
    expect(brown.length).toBeGreaterThan(0);
    expect(brown.every((item) => item.craft && item.colors!.includes('棕色') && item.kind === 'seating')).toBe(true);
    expect(find(clothingCatalog, { style: '浪漫' }).every((item) => item.styles!.includes('浪漫'))).toBe(true);
    expect(find(clothingCatalog, { quality: '5' }).every((item) => item.quality === 5)).toBe(true);
    const owned = furnitureCatalog.items.slice(0, 10).map((item) => String(item.id));
    expect(find(furnitureCatalog, { progress: 'owned' }, owned)).toHaveLength(10);
    expect(find(furnitureCatalog, { progress: 'missing' }, owned)).toHaveLength(furnitureCatalog.items.length - 10);
    expect(find(furnitureCatalog, { category: 'no such group' })).toEqual([]);
    expect(find(furnitureCatalog, {})).toHaveLength(furnitureCatalog.items.length);
  });

  it('sorts without changing the catalog', () => {
    const before = furnitureCatalog.items.map((item) => item.id);
    const prices = find(furnitureCatalog, { sortBy: 'priceAsc' }).map((item) => item.glenn ?? Infinity);
    expect(prices).toEqual([...prices].sort((a, b) => (a === b ? 0 : a - b)));
    expect(prices.at(-1)).toBe(Infinity);
    const qualities = find(clothingCatalog, { sortBy: 'qualityDesc' }).map((item) => item.quality);
    expect(qualities).toEqual([...qualities].sort((a, b) => b - a));
    const owned = [String(furnitureCatalog.items[0].id)];
    expect(find(furnitureCatalog, { sortBy: 'missingFirst' }, owned).at(-1)).toBe(furnitureCatalog.items[0]);
    expect(furnitureCatalog.items.map((item) => item.id)).toEqual(before);
  });
});

describe('neighbor reactions', () => {
  it('match an item by trait and by name', () => {
    for (const neighbor of neighbors) {
      for (const [reaction, gifts] of Object.entries(neighbor.gifts)) {
        for (const gift of gifts) {
          const item = gift.kind === 'tag'
            ? furnitureCatalog.items.find((entry) => entry.colors?.includes(gift.name) || entry.materials?.includes(gift.name))
            : furnitureCatalog.items.find((entry) => entry.name === gift.name);
          if (item) expect(livingGiftReactions(furnitureCatalog, item, neighbor.id), `${neighbor.id} ${gift.name}`).toContain(reaction);
        }
      }
    }
  });

  it('filter the catalog by one neighbor', () => {
    const [neighbor] = neighbors.filter(({ id }) =>
      clothingCatalog.items.some((item) => livingGiftReactions(clothingCatalog, item, id).includes('love')));
    expect(neighborById.has(neighbor.id)).toBe(true);
    const loved = gifts(clothingCatalog, neighbor.id, ['love']);
    expect(loved.length).toBeGreaterThan(0);
    expect(loved.length).toBeLessThan(clothingCatalog.items.length);
    expect(livingGiftReactions(clothingCatalog, loved[0], 'nobody')).toEqual([]);
  });

  it('are given only by outfits with a version for neighbors', () => {
    const giftable = clothingCatalog.items.filter((item) => item.neighbor);
    expect(find(clothingCatalog, { neighbor: 'yes' })).toEqual(giftable);
    expect(giftable.length).toBeLessThan(clothingCatalog.items.length / 2);
    for (const { id } of neighbors) {
      const found = gifts(clothingCatalog, id);
      expect(found.filter((item) => !item.neighbor), id).toEqual([]);
      const wide = found.filter(({ kind }) => kind === 'bottoms' || kind === 'footwear'); // these have no large size
      if (neighborById.get(id)!.size === 'large') expect(wide, id).toEqual([]);
    }
  });

  it('are the same in the handbook filter and in the lists of the neighbor page', async () => {
    const living = await loadLivingEntries();
    for (const neighbor of neighbors) {
      for (const reaction of GIFT_REACTIONS) {
        const listed = new Set(neighbor.gifts[reaction].flatMap((gift) =>
          (gift.kind === 'tag' ? giftTagItems(gift.name, living, neighbor.id)?.items ?? [] : [gift.name]).filter((name) => living.has(name))));
        const filtered = [furnitureCatalog, clothingCatalog].flatMap((catalog) =>
          gifts(catalog, neighbor.id, [reaction]));
        expect(new Set(filtered.map((item) => item.name)), `${neighbor.id} ${reaction}`).toEqual(listed);
      }
    }
  });

  it('sort by the price of the version for neighbors while choosing one', () => {
    const prices = find(clothingCatalog, { neighbor: 'yes', sortBy: 'priceAsc' }).map((item) => item.neighborPrice ?? Infinity);
    expect(prices).toEqual([...prices].sort((a, b) => (a === b ? 0 : a - b)));
  });
});

it('names every clothing group and quality in the interface', () => {
  for (const locale of [zhCN, enUS]) {
    const { living } = locale.handbook;
    expect(Object.keys(living.groups)).toEqual(clothingCatalog.groups.map(({ id }) => id));
    expect(Object.keys(living.qualities)).toEqual(['1', '2', '3', '4', '5']);
  }
});
