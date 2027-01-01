import { describe, expect, it, vi } from 'vitest';

import sample from './fixtures/cuisine-record-sample.json';
import type { CookingRecord } from '@/records/cooking/cookingRecord';
import { inventoryOf, partlyKnown } from './stubs/inventory';
import { RECIPES } from '@/catalog/recipes';
import { cookingDetails } from '@/catalog/handbookCooking';
import { browse, emptySelection, replaceRow } from '@/records/handbookFilters';
import { recipeStatusTags } from '@/records/recipeFilters/recipeFilters';
import type { RecipeStatusInfo } from '@/records/recipeStatus';
import { hasIngredientsFor, getRecipeStatus, uncookedReason } from '@/records/recipeStatus/recipeStatus';

const recipe = (name: string) => RECIPES.find((entry) => entry.name === name)!;
const record = (overrides: Partial<CookingRecord> = {}): CookingRecord => ({
  cooking_level: null,
  recipes: {},
  inventory: null,
  ...overrides,
});
const stock = (items: Record<string, number[]>) => inventoryOf(items);

/** Build the same status tags as the recipe list and test the shared selection against one dish. */
function matchesStatusFilters(
  filters: Partial<Record<keyof ReturnType<typeof recipeStatusTags>, string[]>>,
  info: RecipeStatusInfo,
  cookable: boolean | null,
  collected: boolean,
  albumKnown = false,
): boolean {
  const uncooked = uncookedReason(info, collected, albumKnown);
  const tags = recipeStatusTags({ info, cookable, uncooked }, collected, cookable !== null);
  const value = Object.entries(filters).reduce((s, [key, ids]) => replaceRow(s, key, ids), emptySelection());
  return browse([{ item: info, tags, gifts: {} }], value, () => true).found.length === 1;
}

describe('recipe status', () => {
  it('prefers the record, then the collection, then the cooking level, else unknown', () => {
    const noodles = recipe('乡蔬小麦面'); // unlocks at cooking level 3
    expect(getRecipeStatus(noodles, null)).toMatchObject({ status: 'unknown', basis: 'none', unlockLevel: 3 });
    expect(getRecipeStatus(noodles, record({ cooking_level: 2 }))).toMatchObject({ status: 'locked', basis: 'level' });
    expect(getRecipeStatus(noodles, record({ cooking_level: 3 }))).toMatchObject({ status: 'unlocked', basis: 'level' });
    // a collected dish has been cooked, so it is unlocked whatever the level says
    expect(getRecipeStatus(noodles, record({ cooking_level: 1 }), true)).toMatchObject({ status: 'unlocked', basis: 'album' });
    const manual = record({
      cooking_level: 1,
      recipes: { [noodles.id]: { state: 'unlocked', proficiency: 4, source: 'manual', updated_at: null } },
    });
    expect(getRecipeStatus(noodles, manual, false)).toEqual({ status: 'unlocked', proficiency: 4, basis: 'record', unlockLevel: 3 });
  });

  it('gives dishes outside the recipe list no unlock or proficiency', () => {
    for (const name of ['奇迹盛宴丰年饭', '家常什锦砂锅', '神秘的菜']) {
      const dish = recipe(name);
      const manual = record({ recipes: { [dish.id]: { state: 'locked', proficiency: null, source: 'manual', updated_at: null } } });
      expect(getRecipeStatus(dish, manual, true)).toEqual({ status: 'na', proficiency: null, basis: 'kind', unlockLevel: null });
    }
    const info = getRecipeStatus(recipe('奇迹盛宴丰年饭'), null);
    expect(matchesStatusFilters({ unlock: ['unknown'] }, info, null, false)).toBe(false);
    expect(matchesStatusFilters({}, info, null, false)).toBe(true);
  });

  it('never infers neighbor or quest recipes from the cooking level', () => {
    expect(getRecipeStatus(recipe('竹香苹果冰'), record({ cooking_level: 99 }))).toMatchObject({ status: 'unknown', unlockLevel: null });
    expect(getRecipeStatus(recipe('竹香苹果冰'), record(), true)).toMatchObject({ status: 'unlocked', basis: 'album' });
  });
});

describe('cooking from inventory', () => {
  it('needs one unit per slot, so a material used twice needs two', () => {
    const soup = recipe('时鱼汤'); // two fish slots
    expect(hasIngredientsFor(soup, null)).toBeNull();
    expect(hasIngredientsFor(soup, stock({ 41002: [1, 0, 0] }))).toBe(false);
    expect(hasIngredientsFor(soup, stock({ 41002: [0, 1, 1] }))).toBe(true);
    expect(hasIngredientsFor(soup, stock({ 41002: [1], 41006: [0, 0, 1] }))).toBe(true);
  });

  it('counts an unread stack neither as none nor as stock', () => {
    const soup = recipe('时鱼汤'); // two fish slots
    // One fish read; a white stack whose icon was not read could be the second one.
    const unread = inventoryOf({ 41002: [{ count: 1, sure: true, maybe: true }, 0, 0] }, { unknown: { 41006: [1] } });
    expect(hasIngredientsFor(soup, unread)).toBeNull();
    expect(hasIngredientsFor(soup, { ...unread, unknown: {} })).toBeNull();
    // No fish the soup takes is blue, so a blue stack cannot help: the soup is short for sure.
    const blue = inventoryOf({ 41002: [1, 0, 0] }, { unknown: { 30215: [0] } });
    expect(hasIngredientsFor(soup, blue)).toBe(false);
    // Enough was read: unread stacks do not matter.
    expect(hasIngredientsFor(soup, { ...unread, ...inventoryOf({ 41002: [2, 0, 0] }) })).toBe(true);
    // A named stack with no count could hold any number.
    const uncounted = inventoryOf({ 41002: [1, { unread: true }, 0] });
    expect(hasIngredientsFor(soup, uncounted)).toBeNull();
  });

  it('never calls a dish short when the scan did not cover the whole list', () => {
    const soup = recipe('时鱼汤');
    const partial = partlyKnown({ 41002: [1, 0, 0], 41006: [{ old: 5 }, null, null] });
    expect(hasIngredientsFor(soup, partial)).toBeNull(); // old counts are not stock either
    expect(hasIngredientsFor(soup, partlyKnown({ 41002: [2, 0, 0] }))).toBe(true);
  });

  it('gives up at once when one slot has nothing, without trying the other slots first', () => {
    // 前三格分别有 14、79、24 种候选，最后一格只有一种
    const curry = recipe('梦幻蒜蓉海鲜咖');
    const slots = cookingDetails[curry.name]!.slotItems!;
    const last = new Set(slots[3]);
    const items = Object.fromEntries(
      slots.slice(0, 3).flat().filter((id) => !last.has(id)).map((id) => [id, [9]]),
    );
    const lookups = vi.spyOn(Map.prototype, 'get');
    try {
      expect(hasIngredientsFor(curry, stock(items))).toBe(false);
      expect(lookups.mock.calls.length).toBeLessThan(1000);
    } finally {
      lookups.mockRestore();
    }
    expect(hasIngredientsFor(curry, stock({ ...items, [slots[3][0]]: [1] }))).toBe(true);
  });

  it('cannot judge dishes without slot candidates', () => {
    const feast = RECIPES.find((entry) => entry.ingredients.length === 0)!;
    expect(hasIngredientsFor(feast, stock({ 41002: [9, 9, 9] }))).toBeNull();
  });

  it('reads the sample record format', () => {
    const { inventory: stored, ...data } = sample as unknown as CookingRecord & { schema_version: number; inventory: { items: Record<string, number[]> } };
    expect(data.schema_version).toBe(1);
    for (const [id, counts] of Object.entries(stored.items)) {
      expect(id).toMatch(/^\d+$/);
      expect(counts.length).toBeGreaterThanOrEqual(1);
      expect(counts.length).toBeLessThanOrEqual(3);
    }
    expect(hasIngredientsFor(recipe('菌菇汤'), stock(stored.items))).toBe(true);
    expect(getRecipeStatus(recipe('菌菇汤'), data as CookingRecord)).toMatchObject({ status: 'unlocked', proficiency: 2 });
  });
});

describe('status filters', () => {
  const locked = getRecipeStatus(recipe('乡蔬小麦面'), record({ cooking_level: 1 }));
  const perfect = getRecipeStatus(
    recipe('菌菇汤'),
    record({ recipes: { [recipe('菌菇汤').id]: { state: 'unlocked', proficiency: 4, source: 'manual', updated_at: null } } }),
  );
  const noTier = getRecipeStatus(recipe('菌菇汤'), record(), true);

  it('matches everything when nothing is selected', () => {
    expect(matchesStatusFilters({}, locked, null, false)).toBe(true);
  });

  it('combines several unlock states', () => {
    const f = { unlock: ['locked', 'unknown'] };
    expect(matchesStatusFilters(f, locked, null, false)).toBe(true);
    expect(matchesStatusFilters(f, perfect, null, false)).toBe(false);
  });

  it('limits proficiency to unlocked dishes, with a choice for no tier', () => {
    expect(matchesStatusFilters({ proficiency: ['3', '4'] }, perfect, null, false)).toBe(true);
    expect(matchesStatusFilters({ proficiency: ['3', '4'] }, noTier, null, false)).toBe(false);
    expect(matchesStatusFilters({ proficiency: ['none'] }, noTier, null, false)).toBe(true);
    expect(matchesStatusFilters({ proficiency: ['none'] }, locked, null, false)).toBe(false);
  });

  it('keeps cookable and collection as separate switches', () => {
    // the stock check ignores the lock, so it can find dishes that only need unlocking
    expect(matchesStatusFilters({ stock: ['yes'] }, locked, true, false)).toBe(true);
    expect(matchesStatusFilters({ unlock: ['locked'], stock: ['yes'] }, locked, true, false)).toBe(true);
    expect(matchesStatusFilters({ unlock: ['locked'], stock: ['yes'] }, locked, false, false)).toBe(false);
    expect(matchesStatusFilters({ stock: ['yes'] }, perfect, true, false)).toBe(true);
    expect(matchesStatusFilters({ progress: ['missing'] }, perfect, null, true)).toBe(false);
    expect(matchesStatusFilters({ unlock: ['unlocked'], stock: ['yes'] }, perfect, false, false)).toBe(false);
  });
});

describe('not cooked', () => {
  const soup = recipe('菌菇汤');
  const tier = (proficiency: 0 | 1 | 2 | 3 | 4 | null) =>
    getRecipeStatus(
      soup,
      record({ recipes: { [soup.id]: { state: 'unlocked', proficiency, source: 'manual', updated_at: null } } }),
    );

  it('joins To master and dishes still black and white in the collection', () => {
    expect(uncookedReason(tier(0), true, true)).toBe('pending');
    expect(uncookedReason(tier(0), false, true)).toBe('both');
    expect(uncookedReason(tier(2), false, true)).toBe('album');
    expect(uncookedReason(tier(2), true, true)).toBeNull();
    // unlocked without a tier says nothing about cooking
    expect(uncookedReason(tier(null), true, true)).toBeNull();
  });

  it('leaves the collection out when this device has no collection data', () => {
    expect(uncookedReason(tier(2), false, false)).toBeNull();
    expect(uncookedReason(tier(0), false, false)).toBe('pending');
    const unknown = getRecipeStatus(recipe('竹香苹果冰'), record());
    expect(uncookedReason(unknown, false, false)).toBeNull();
  });

  it('judges locked and N/A dishes by the collection alone', () => {
    const locked = getRecipeStatus(recipe('乡蔬小麦面'), record({ cooking_level: 1 }));
    expect(uncookedReason(locked, false, true)).toBe('album');
    expect(uncookedReason(locked, false, false)).toBeNull();
    const feast = getRecipeStatus(recipe('奇迹盛宴丰年饭'), null);
    expect(uncookedReason(feast, false, true)).toBe('album');
    expect(uncookedReason(feast, true, true)).toBeNull();
    expect(uncookedReason(feast, false, false)).toBeNull();
  });

  it('filters on the same rule', () => {
    const f = { uncooked: ['yes'] };
    expect(matchesStatusFilters(f, tier(0), null, true, false)).toBe(true);
    expect(matchesStatusFilters(f, tier(3), null, false, true)).toBe(true);
    expect(matchesStatusFilters(f, tier(3), null, false, false)).toBe(false);
    expect(matchesStatusFilters(f, tier(3), null, true, true)).toBe(false);
    expect(matchesStatusFilters({ ...f, proficiency: ['3'] }, tier(3), null, false, true)).toBe(true);
    expect(matchesStatusFilters({}, tier(3), null, true, true)).toBe(true);
  });
});
