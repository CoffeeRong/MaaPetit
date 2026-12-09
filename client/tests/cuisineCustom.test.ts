import { describe, expect, it } from 'vitest';
import {
  MATERIAL_PRICES,
  getMaterialByName,
  getSlotCandidateMaterials,
  getSlotPricingMaterials,
  searchMaterials,
} from '@/utils/materialPrices';
import {
  CUISINE_RECIPES,
  filterRecipes,
  findCraftableRecipes,
  getRecipeMaterialCost,
  getRecipeMaterialCostBreakdown,
  getStaminaPerCoin,
  type CuisineRecipe,
} from '@/utils/cuisineRecipes';
import {
  applySlotSelection,
  createEmptyCuisineCustom,
  mergeCuisineCustom,
  sanitizeCuisineCustom,
  type CuisineCustomData,
} from '@/services/cuisineCustomService';

function findRecipe(name: string): CuisineRecipe {
  const found = CUISINE_RECIPES.find((r) => r.name === name);
  if (!found) throw new Error(`Recipe not found: ${name}`);
  return found;
}

describe('material pinyin search', () => {
  it('matches by Chinese name, full pinyin, initials, and prefixes (case-insensitive)', () => {
    expect(MATERIAL_PRICES.every((m) => /^[a-z]+$/.test(m.pinyin))).toBe(true);
    expect(MATERIAL_PRICES.every((m) => /^[a-z]+$/.test(m.pinyinInitials))).toBe(true);

    const byName = searchMaterials('草鱼');
    expect(byName.some((m) => m.name === '草鱼')).toBe(true);

    const byPinyin = searchMaterials('caoyu');
    expect(byPinyin.some((m) => m.name === '草鱼')).toBe(true);

    const byInitials = searchMaterials('cy');
    expect(byInitials.some((m) => m.name === '草鱼')).toBe(true);

    const byPrefix = searchMaterials('CAO');
    expect(byPrefix.some((m) => m.name === '草鱼')).toBe(true);

    // 空查询返回全部
    expect(searchMaterials('  ').length).toBe(MATERIAL_PRICES.length);
  });
});

describe('slot selection pricing', () => {
  it('uses the selected material price for the specified slot only', () => {
    const soup = findRecipe('时鱼汤');
    const grassCarp = getMaterialByName('草鱼')!;
    const tigerGrouper = getMaterialByName('老虎斑')!; // 20 碎钱，是该槽最贵的普通鱼
    expect(getSlotCandidateMaterials(soup.ingredients[0]).some((m) => m.id === tigerGrouper.id)).toBe(
      true,
    );

    // 默认：两个鱼类槽各取最低 14
    expect(getRecipeMaterialCost(soup)).toBe(14 + 14);

    // 仅指定槽 0 为老虎斑(20)：20 + 14 = 34
    const cost = getRecipeMaterialCost(soup, { '0': tigerGrouper.id })!;
    expect(cost).toBe(20 + 14);
    expect(getStaminaPerCoin(soup, { '0': tigerGrouper.id })).toBeCloseTo(40 / 34, 5);

    // 指定槽 0 草鱼(14)、槽 1 老虎斑(20)：14 + 20 = 34
    expect(getRecipeMaterialCost(soup, { '0': grassCarp.id, '1': tigerGrouper.id })).toBe(34);

    // 悬停明细：被指定槽位的候选仅含指定材料
    const breakdown = getRecipeMaterialCostBreakdown(soup, { '0': tigerGrouper.id });
    expect(breakdown[0].candidates.map((c) => c.name)).toEqual(['老虎斑']);
    expect(breakdown[0].price).toBe(20);
    expect(breakdown[1].candidates.length).toBe(30);
    expect(breakdown[1].price).toBe(14);
  });

  it('dropdown candidates cover every price tier while pricing stays on the cheapest tier', () => {
    const soup = findRecipe('时鱼汤');
    const all = getSlotCandidateMaterials(soup.ingredients[0]);
    const pricing = getSlotPricingMaterials(soup.ingredients[0]);
    // 下拉=全部可放（普通 30 + 特优 63 + 顶级 32）
    expect(all.length).toBe(125);
    expect(all.filter((m) => m.quality === 2).length).toBe(63);
    expect(all.filter((m) => m.quality === 3).length).toBe(32);
    // 默认计价仍只按普通档最低价
    expect(pricing.length).toBe(30);
    expect(Math.min(...pricing.map((m) => m.sellPrices[0]))).toBe(14);
  });

  it('ignores selections whose material is not a valid candidate for the slot', () => {
    const soup = findRecipe('时鱼汤');
    const melon = getMaterialByName('甜瓜')!; // 不在鱼类槽候选内
    expect(getSlotCandidateMaterials(soup.ingredients[0]).some((m) => m.id === melon.id)).toBe(
      false,
    );
    // 脏数据不应影响计价：回退到该槽最低价
    expect(getRecipeMaterialCost(soup, { '0': melon.id })).toBe(14 + 14);
    const breakdown = getRecipeMaterialCostBreakdown(soup, { '0': melon.id });
    expect(breakdown[0].price).toBe(14);
    expect(breakdown[0].candidates.length).toBe(30);
  });

  it('threads slot selections through filterRecipes and findCraftableRecipes sorting', () => {
    const soup = findRecipe('时鱼汤');
    const expensive = getSlotCandidateMaterials(soup.ingredients[0]).find(
      (m) => m.name === '老虎斑',
    )!;

    const byEff = filterRecipes({ sortBy: 'efficiency_desc' });
    const rankDefault = byEff.findIndex((r) => r.id === soup.id);

    const byEffCustom = filterRecipes({
      sortBy: 'efficiency_desc',
      slotSelections: { 时鱼汤: { '0': expensive.id, '1': expensive.id } },
    });
    const rankCustom = byEffCustom.findIndex((r) => r.id === soup.id);
    expect(rankCustom).toBeGreaterThan(rankDefault);

    const pantry = findCraftableRecipes(
      ['any_fish'],
      'normal_only',
      'efficiency_desc',
      'all',
      { 时鱼汤: { '0': expensive.id } },
    );
    expect(pantry.craftable.some((r) => r.id === soup.id)).toBe(true);
  });
});

describe('cuisine custom persistence model', () => {
  const caoyu = getMaterialByName('草鱼')!.id;
  const laohuban = getMaterialByName('老虎斑')!.id;

  it('applySlotSelection adds, updates and prunes dish entries', () => {
    let data = applySlotSelection(createEmptyCuisineCustom(), '时鱼汤', 0, caoyu);
    expect(data.dishes['时鱼汤']).toEqual({ '0': caoyu });

    data = applySlotSelection(data, '时鱼汤', 1, laohuban);
    expect(data.dishes['时鱼汤']).toEqual({ '0': caoyu, '1': laohuban });

    // 更新同槽位
    data = applySlotSelection(data, '时鱼汤', 0, laohuban);
    expect(data.dishes['时鱼汤']).toEqual({ '0': laohuban, '1': laohuban });

    // 只剩一个槽位有指定时保留
    data = applySlotSelection(data, '时鱼汤', 1, null);
    expect(data.dishes['时鱼汤']).toEqual({ '0': laohuban });

    // 全部回到不指定后删除菜品项
    data = applySlotSelection(data, '时鱼汤', 0, null);
    expect(data.dishes['时鱼汤']).toBeUndefined();
    expect(Object.keys(data.dishes)).toHaveLength(0);

    // 对未自定义菜品执行不指定是幂等的
    const same = applySlotSelection(data, '时鱼汤', 0, null);
    expect(same).toBe(data);
  });

  it('merges pre-load local edits over disk data by touched dish', () => {
    const disk: CuisineCustomData = {
      version: 1,
      dishes: { 时鱼汤: { '0': caoyu }, 肉饼蒸蛋: { '0': 2000050 } },
    };
    const local: CuisineCustomData = { version: 1, dishes: { 时鱼汤: { '0': laohuban } } };

    // 动过的菜：内存优先；没动过的菜：保留磁盘数据
    const merged = mergeCuisineCustom(disk, local, ['时鱼汤']);
    expect(merged.dishes['时鱼汤']).toEqual({ '0': laohuban });
    expect(merged.dishes['肉饼蒸蛋']).toEqual({ '0': 2000050 });

    // 动过且改回「不指定」：删除磁盘上的该项
    const cleared = mergeCuisineCustom(disk, createEmptyCuisineCustom(), ['肉饼蒸蛋']);
    expect(cleared.dishes['肉饼蒸蛋']).toBeUndefined();
    expect(cleared.dishes['时鱼汤']).toEqual({ '0': caoyu });

    // 无改动时与磁盘数据一致
    expect(mergeCuisineCustom(disk, createEmptyCuisineCustom(), []).dishes).toEqual(disk.dishes);
  });

  it('sanitizeCuisineCustom drops stale entries', () => {
    const soup = findRecipe('时鱼汤');
    const validSlot = String(soup.ingredients.length - 1);
    const dirty = sanitizeCuisineCustom({
      version: 1,
      dishes: {
        时鱼汤: { '0': caoyu, [validSlot]: laohuban },
        不存在的菜: { '0': caoyu },
        肉饼蒸蛋: { '0': caoyu }, // 苹果/鱼类 id 不在 肉/蛋 槽候选内
        神秘的茶: { '0': caoyu }, // 无固定槽位
        甜瓜珍色花茶: { '99': caoyu }, // 槽位越界
      },
    } as never);
    expect(dirty.dishes).toEqual({ 时鱼汤: { '0': caoyu, [validSlot]: laohuban } });

    expect(sanitizeCuisineCustom(null).dishes).toEqual({});
    expect(sanitizeCuisineCustom({ version: 2 } as never).dishes).toEqual({});
    expect(sanitizeCuisineCustom({ version: 1, dishes: null } as never).dishes).toEqual({});
  });
});
