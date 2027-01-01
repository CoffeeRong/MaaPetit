import { giftReactions, handbookReactions } from '@/catalog/giftReactions';
import { recipeTags } from '@/catalog/handbookCooking';
import { flag } from '@/catalog/handbookFilters';
import { searchRecipes, RECIPES } from '@/catalog/recipes';
import { sortRecipes, type RecipeSortMode } from '@/catalog/recipeValue';
import { explorable } from '@/records/cookingPlan';
import { browse, emptySelection, progressOf } from '@/records/handbookFilters';
import { ingredientsDamaged } from '@/records/inventory';
import { isMarked } from '@/records/marks';
import { isCookableNow, type RecipeStatuses } from '@/records/recipeStatus';

export const NO_FILTERS = {
  value: emptySelection(),
  query: '',
  sortBy: 'default' as RecipeSortMode,
};
export type RecipeFilters = typeof NO_FILTERS;

/** 解锁、库存和未烹饪都沿用卡片上的判定。未解锁的菜没有档位，已解锁但没记熟练度才归到 none。 */
export function recipeStatusTags(
  { info, cookable, uncooked }: ReturnType<RecipeStatuses['of']>,
  marked: boolean | null,
  hasStock: boolean,
) {
  const known = marked !== null;
  return {
    progress: progressOf(marked),
    unlock: known ? [info.status] : undefined,
    proficiency: known ? info.status === 'unlocked' ? [String(info.proficiency ?? 'none')] : [] : undefined,
    uncooked: flag(known ? uncooked !== null : undefined),
    stock: flag(hasStock ? isCookableNow(info, cookable) : undefined),
  };
}

/** 卡片可以显示上次读到的状态，筛选与批量加入探索只认当前可读的记录。 */
export function browseRecipes({ value, query, sortBy }: RecipeFilters, statuses: RecipeStatuses, recordReady: boolean) {
  // 收集筛选只看账号已标记的菜，和页头计数一致。探索还要区分从未同步过的图鉴。
  const owned = recordReady ? statuses.owned : null;
  const hasStock = statuses.inventory !== null && !ingredientsDamaged(statuses.inventory);
  const search = query.trim() ? new Set(searchRecipes(query)) : null;
  const rows = RECIPES.map(item => {
    const facts = statuses.of(item.id);
    const collected = isMarked(statuses.collected, item.id);
    return {
      item,
      tags: {
        ...recipeTags(item),
        ...recipeStatusTags(facts, isMarked(owned, item.id), hasStock),
        explore: flag(owned ? explorable(facts.info, item, collected) : undefined),
      },
      gifts: handbookReactions(item, id => giftReactions(item, id)),
    };
  });
  const result = browse(rows, value, recipe => !search || search.has(recipe));
  const unlocked = recordReady ? result.found.map(item => statuses.of(item.id).info).filter(info => info.status === 'unlocked') : null;
  const summary = unlocked && { unlocked: unlocked.length, perfect: unlocked.filter(info => info.proficiency === 4).length };
  return { ...result, found: sortRecipes(result.found, sortBy), summary };
}
