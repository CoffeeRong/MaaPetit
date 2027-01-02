import { RECIPES, isZeroRareRecipe } from '@/catalog/recipes';
import { giftReactions, handbookReactions } from '@/catalog/giftReactions';
import { recipeTags } from '@/catalog/handbookCooking';
import { GIFT_REACTIONS } from '@/catalog/neighborGifts';
import { describe, expect, it } from 'vitest';
import i18n from '@/i18n';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { arrangeFields, type Field } from '@/components/items/HandbookFilterFields';
import { browseCreatures, encounterPresets } from '@/records/creaturePlan';
import {
  avoidDislikes, browse, emptySelection, menuChoices, pickedTags, removeTag, replaceRow, toggleTag,
  type Selection,
} from '@/records/handbookFilters';
import { browseLiving } from '@/records/living';

const winter = (selection: Selection) =>
  browseCreatures({ selection, query: '', now: false, sort: 'default' }, null, 'winter', 'night');
const field = (key: string, parent?: string): Field => ({ key, title: key, parent });

describe('shared handbook filter controls', () => {
  it('keeps independent category switches apart from progress tags and ordinary flags', () => {
    const category = { ...field('secret'), flag: 'category' as const };
    const status = { ...field('progress'), quickTags: true };
    const flag = { ...field('bag'), flag: true };
    const value = emptySelection();
    const result = browse([{ item: 1, gifts: {}, tags: { secret: ['yes'], progress: ['owned'], bag: ['yes'] } }], value, () => true);
    const layout = arrangeFields([category, status, flag], result, value);
    expect(layout.categoryFlags).toEqual([category]);
    expect(layout.status).toEqual([status, flag]);
  });

  it('places short and long details with their parent, independently of search hits', () => {
    for (const [k, size] of [['cabinets', 5], ['entertainment', 6]] as const) {
      const value = replaceRow(emptySelection(), 'kind', [k]);
      for (const query of ['', 'no match here']) {
        const result = browseLiving(furnitureCatalog, value, query, 'zh-CN', 'default', new Set(), null, null);
        const fields = [field('kind'), field('quality'), field('sub', 'kind')];
        const { dropdowns, more } = arrangeFields(fields, result, value);
        expect(result.counts.sub.size).toBe(size);
        expect(dropdowns.flat().map(f => f.key)).toEqual(['quality']);
        expect(more.map(f => f.key)).toEqual(['kind', 'sub']);
      }
    }
    const value = replaceRow(emptySelection(), 'area', ['starsea']);
    const result = winter(value);
    const fields = [field('area'), field('scope', 'area'), field('islet', 'area')];
    expect(result.counts.islet.size).toBeGreaterThan(5);
    expect(arrangeFields(fields, result, value).dropdowns).toEqual([fields]);
  });

  it('keeps five choices in a dropdown, does not count unrecorded proficiency and counts presets only once', () => {
    const value = emptySelection();
    const result = winter(value);
    const presets = encounterPresets('time', 'winter', result.singleCounts.time).map(p => ({ ...p, label: p.id }));
    const order = ['0', '1', '2', '3', '4', 'none'];
    const fields = [{ ...field('time'), presets }, { ...field('proficiency'), order, ungraded: 'none' },
      { ...field('set'), order }, { ...field('category'), quickTags: true }];
    const layout = arrangeFields(fields, { ...result, counts: { ...result.counts, proficiency: new Map() } }, value);
    expect(layout.dropdowns.flat()).toEqual(fields.slice(0, 2));
    expect(layout.more).toEqual([fields[2]]);
    expect(layout.status).toEqual([fields[3]]);
  });

  it('removes a complete time preset once and a manual exclusion separately', () => {
    const start = emptySelection();
    const presets = encounterPresets('time', 'winter', winter(start).singleCounts.time);
    const day = menuChoices(start, 'time', ['all', 'day', 'night'], presets).pick('day');
    const snow = toggleTag(day, 'weather', 'snow');
    expect(winter(snow).found).toHaveLength(9);
    const picked = pickedTags(snow, 'time', presets);
    expect(picked).toEqual([{ key: 'time', id: 'day', negative: false, preset: true }]);
    expect(winter(removeTag(snow, picked[0])).found).toHaveLength(10);
    expect(winter(removeTag(snow, pickedTags(snow, 'weather')[0])).found).toHaveLength(225);
    const negative = toggleTag(day, 'time', 'night', true);
    const tags = pickedTags(negative, 'time', presets);
    expect(tags).toHaveLength(3);
    expect(removeTag(negative, tags[2])).toEqual(day);
  });

  it('keeps a pending record distinct from an empty record and leaves unrelated filters usable', () => {
    const value = toggleTag(emptySelection(), 'wish', 'yes');
    const rows = (wish?: string[]) => [{ item: 1, tags: { wish, quality: ['a'] }, gifts: {} }];
    expect(browse(rows(), value, () => true)).toMatchObject({ waiting: ['wish'], found: [] });
    expect(browse(rows([]), value, () => true)).toMatchObject({ waiting: [], found: [] });
    expect(browse(rows(['yes']), value, () => true).found).toEqual([1]);
    expect(browse(rows(), removeTag(value, pickedTags(value, 'wish')[0]), () => true).found).toEqual([1]);
  });

  it('applies exclusions even when just one positive reaction is enough', () => {
    const gifts = toggleTag(toggleTag(emptySelection(), 'gift:manna', 'like'), 'gift:yunguo', 'like');
    const matches = (s: Selection) => browseLiving(furnitureCatalog, s, '', 'zh-CN', 'default', null, null, null);
    expect(matches(gifts).found).toHaveLength(45);
    expect(matches(gifts).conflicts).toBe(15);
    expect(matches(avoidDislikes(gifts)).found).toHaveLength(30);
    const either = { ...gifts, together: { gifts: false } };
    expect(matches(either).found).toHaveLength(387);
    expect(matches(avoidDislikes(either)).conflicts).toBe(0);
  });
});

it('registers the whole filter section in all six locales without using fallback strings', () => {
  const keys = Object.keys(i18n.getResourceBundle('zh-CN', 'translation').filters);
  expect(keys).toEqual(expect.arrayContaining(['editSelection', 'unrecorded', 'clear', 'moreFilters', 'waiting', 'remove']));
  for (const lng of ['zh-CN', 'zh-TW', 'en-US', 'ko-KR', 'vi-VN', 'ja-JP']) {
    expect(keys.filter(k => !i18n.exists('filters.' + k, { lng, fallbackLng: false })), lng).toEqual([]);
  }
});

const recipe = (name: string) => RECIPES.find((entry) => entry.name === name)!;

describe('cooking handbook filter by neighbor', () => {
  it('reads reactions by tag and by name, one each, in a fixed order', () => {
    // 哈佩诺: 卡拉红汁炖肉 is a stew (liked by tag) and named among the loved gifts.
    expect(giftReactions(recipe('卡拉红汁炖肉'), 'harpeno')).toEqual(['love', 'like']);
    expect(giftReactions(recipe('轰炸大菇肉'), 'rebella')).toContain('love');
    expect(giftReactions(recipe('果蔬沙拉'), 'msafiri')).toContain('dislike');
  });

  it('keeps every dish without a neighbor, any reaction with no reaction chosen, and the chosen ones otherwise', () => {
    const stew = recipe('卡拉红汁炖肉');
    const salad = recipe('果蔬沙拉');
    const rows = RECIPES.map(item => ({
      item, tags: recipeTags(item), gifts: handbookReactions(item, id => giftReactions(item, id)),
    }));
    const found = (key: string, values: readonly string[]) =>
      browse(rows, replaceRow(emptySelection(), key, values), () => true).found;
    expect(found('gift:harpeno', [])).toContain(salad);
    expect(found('gift:harpeno', GIFT_REACTIONS)).toContain(stew);
    expect(found('gift:harpeno', ['dislike'])).not.toContain(stew);
    expect(found('gift:harpeno', ['love'])).toContain(stew);
    expect(found('gift:msafiri', ['love', 'like'])).not.toContain(salad);
    const any = found('gift:msafiri', GIFT_REACTIONS);
    expect(any.length).toBeGreaterThan(0);
    expect(any.every(item => giftReactions(item, 'msafiri').length > 0)).toBe(true);
    for (const key of ['appliance', 'category', 'quality', 'buffFamily'] as const) {
      expect(found(key === 'buffFamily' ? 'buff' : key, [stew[key]])).toEqual(RECIPES.filter(r => r[key] === stew[key]));
    }
    expect(found('ordinary', ['yes'])).toEqual(RECIPES.filter(isZeroRareRecipe));
  });
});
