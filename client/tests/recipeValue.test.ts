import { describe, expect, it } from 'vitest';
import {
  MATERIAL_PRICES,
  getMaterialByName,
  getMaterialSellPrice,
  getSlotCandidateMaterials,
} from '@/catalog/materialPrices';
import { RECIPES, searchRecipes, type Recipe } from '@/catalog/recipes';
import { cookingProfit, recipeValue, sortRecipes, staminaPerCoin, type RecipeSortMode } from '@/catalog/recipeValue';

function findRecipe(name: string): Recipe {
  const found = RECIPES.find((r) => r.name === name);
  if (!found) {
    throw new Error(`Recipe not found: ${name}`);
  }
  return found;
}

describe('materialPrices dataset', () => {
  it('loads all 616 material entries with unique IDs and valid star prices', () => {
    expect(MATERIAL_PRICES.length).toBe(616);
    const ids = new Set(MATERIAL_PRICES.map((m) => m.id));
    expect(ids.size).toBe(MATERIAL_PRICES.length);

    for (const entry of MATERIAL_PRICES) {
      const isCreature =
        entry.category === 'aquatic' ||
        entry.category === 'coastal' ||
        entry.category === 'terrestrial';
      if (isCreature) {
        expect(entry.sellPrices).toHaveLength(3);
        const [s1, s2, s3] = entry.sellPrices as readonly [number, number, number];
        expect(s1).toBeGreaterThan(0);
        expect(s2).toBeGreaterThanOrEqual(s1);
        expect(s3).toBeGreaterThanOrEqual(s2);
      } else {
        expect(entry.sellPrices).toHaveLength(1);
        expect(entry.sellPrices[0]).toBeGreaterThan(0);
      }
    }
  });

  it('resolves 1/2/3 star sell prices for creatures and buyPrice=10 for meat/egg/milk', () => {
    const koi = getMaterialByName('三色锦鲤');
    expect(koi).toBeDefined();
    expect(getMaterialSellPrice(koi!, 1)).toBe(35);
    expect(getMaterialSellPrice(koi!, 2)).toBe(39);
    expect(getMaterialSellPrice(koi!, 3)).toBe(46);

    for (const name of ['肉', '蛋', '奶']) {
      const item = getMaterialByName(name);
      expect(item).toBeDefined();
      expect(getMaterialSellPrice(item!, 1)).toBe(2);
      expect(item!.buyPrice).toBe(10);
    }
  });
});

describe('material pinyin', () => {
  it('has a full pinyin and initials for every material', () => {
    expect(MATERIAL_PRICES.every((m) => /^[a-z]+$/.test(m.pinyin))).toBe(true);
    expect(MATERIAL_PRICES.every((m) => /^[a-z]+$/.test(m.pinyinInitials))).toBe(true);
  });
});

describe('slot candidates', () => {
  it('offers every quality the slot accepts, and nothing else', () => {
    const fish = getSlotCandidateMaterials(findRecipe('时鱼汤').ingredients[0]);
    // 普通 30 + 特优 63 + 顶级 32
    expect(fish.length).toBe(125);
    expect(fish.filter((m) => m.quality === 2).length).toBe(63);
    expect(fish.filter((m) => m.quality === 3).length).toBe(32);
    expect(fish.some((m) => m.name === '甜瓜')).toBe(false);

    const melonTea = findRecipe('甜瓜珍色花茶');
    const melons = getSlotCandidateMaterials(melonTea.ingredients[0]);
    expect(melons.some((m) => m.name === '瘦小甜瓜')).toBe(true);
    expect(melons.some((m) => m.quality === 3)).toBe(true);
    // 紫槽最低要特优：16 种紫花 + 7 种金花（#1447 修正后位于第 2 槽）
    const flowers = getSlotCandidateMaterials(melonTea.ingredients[1]);
    expect(flowers.length).toBe(23);
    expect(flowers.every((m) => m.quality >= 2)).toBe(true);
  });
});

describe('recipe sorting', () => {
  it('sorts by Strength, then by fewer ingredients, and keeps the game order otherwise', () => {
    expect(sortRecipes(searchRecipes(''), 'default')).toEqual([...RECIPES]);
    const sorted = sortRecipes(RECIPES, 'stamina_desc');
    expect(sorted.length).toBe(RECIPES.length);
    for (let i = 1; i < sorted.length; i++) {
      const [a, b] = [sorted[i - 1], sorted[i]];
      const [sa, sb] = [a.stamina ?? -1, b.stamina ?? -1];
      expect(sa > sb || (sa === sb && a.ingredients.length <= b.ingredients.length), b.name).toBe(true);
    }
  });

  it.each<[RecipeSortMode, (recipe: Recipe) => number | null]>([
    ['efficiency_desc', staminaPerCoin], ['profit_desc', cookingProfit],
  ])('sorts by %s, with the dishes nobody can price last', (sortBy, valueOf) => {
    const values = sortRecipes(RECIPES, sortBy).map(valueOf);
    const known = values.filter((value) => value !== null);
    expect(known.length).toBeGreaterThan(140);
    expect(values.slice(0, known.length)).toEqual([...known].sort((a, b) => b - a));
    expect(values).toHaveLength(RECIPES.length);
  });
});

describe('what a dish is worth', () => {
  it('takes the cheapest ingredient of every slot at one star, and sells it at Perfect mastery', () => {
    const recipe = findRecipe('和煦花果茶');
    const value = recipeValue(recipe)!;
    expect(value.slots.map(({ price }) => price)).toEqual([2, 2]);
    expect(value).toMatchObject({ cost: 4, sale: 5 });
    expect([staminaPerCoin(recipe), cookingProfit(recipe)]).toEqual([7.5, 1]);
    for (const { slot, price, materials } of value.slots) {
      expect(materials.length).toBeGreaterThan(0);
      const cheaper = getSlotCandidateMaterials(slot, recipe.appliance).filter((material) => getMaterialSellPrice(material) < price);
      expect(cheaper).toEqual([]);
    }
  });

  it('leaves out stunted crops, which sell for half', () => {
    const used = RECIPES.flatMap((recipe) => recipeValue(recipe)?.slots ?? []).flatMap(({ materials }) => materials);
    expect(used.filter(({ category, quality }) => category === 'crop' && quality === 0)).toEqual([]);
    expect(recipeValue(findRecipe('暖暖阳汤面'))!.cost).toBe(24);
    expect(recipeValue(findRecipe('番茄烤薯饼'))!.cost).toBe(48);
  });

  it('counts what the shop sells at its shop price, so such a dish can lose money', () => {
    const losing = RECIPES.filter((recipe) => (cookingProfit(recipe) ?? 0) < 0);
    expect(losing.length).toBeGreaterThan(0);
    for (const recipe of losing) {
      expect(recipeValue(recipe)!.slots.some(({ materials }) => materials.some((material) => material.buyPrice)), recipe.name).toBe(true);
    }
  });

  it('is unknown for a dish without fixed ingredients', () => {
    const loose = RECIPES.filter((recipe) => !recipe.ingredients.length);
    expect(loose.length).toBeGreaterThan(0);
    expect(loose.every((recipe) => recipeValue(recipe) === null && staminaPerCoin(recipe) === null && cookingProfit(recipe) === null)).toBe(true);
  });
});
