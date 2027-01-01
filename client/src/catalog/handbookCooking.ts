import details from '@/data/handbook/cookingDetails.json';
import cropData from '@/data/handbook/cropDetails.json';
import {
  RECIPES, PANTRY_OPTIONS, expandPantrySelection, isZeroRareRecipe,
  type CookingApplianceId, type Recipe, type CookingTag,
} from './recipes';
import { creatureById } from './handbookCreatures';
import { getMaterialById, isMaterialAllowedForAppliance } from './materialPrices';
import type { HandbookNames } from './gameNames';

interface RecipeDetails {
  enName: string;
  twName: string;
  description: HandbookNames | null;
  level: number | null;
  unlockKind: string;
  unlockSource: string | null;
  learnXp: number | null;
  cookXp: number | null;
  favor: number | null;
  notes: string[];
  slotItems: string[][];
}

export const cookingDetails: Readonly<Record<string, RecipeDetails>> = details.recipes;
export const cookingItems: Readonly<Record<string, { name: string; enName: string; price: number; quality: number }>> = details.items;
export const recipeById = new Map(RECIPES.map((recipe) => [recipe.id, recipe]));
export const recipeByName = new Map(RECIPES.map((recipe) => [recipe.name, recipe]));

const ingredientByName = new Map(PANTRY_OPTIONS.filter((option) => !option.isCategory)
  .map(({ label, id }) => [label, id]));
const ingredientByCropItem = new Map(Object.values(cropData.crops).flatMap(({ ingredientId, fruits }) =>
  Object.values(fruits).map((id) => [String(id), ingredientId.replaceAll('-', '_') as CookingTag] as const)));

// 拾贝粥 lists the cooking catalog's full shellfish group, alongside its grain group.
const shellfishIds = new Set(cookingDetails['拾贝粥'].slotItems.flat()
  .filter((id) => creatureById.get(id)?.kind === 'shore'));
const minimumQuality = { normal: 0, purple: 2, gold: 3 };

function pantryForItem(itemId: string, name: string, appliance?: CookingApplianceId) {
  const ingredient = ingredientByCropItem.get(itemId) ?? ingredientByName.get(name);
  if (ingredient === 'corn') return expandPantrySelection(['corn', 'any_grain'], appliance);
  if (ingredient) return expandPantrySelection([ingredient], appliance);
  if (creatureById.get(itemId)?.kind === 'fish') return expandPantrySelection(['any_fish'], appliance);
  if (shellfishIds.has(itemId)) return expandPantrySelection(['shellfish'], appliance);
  if (creatureById.get(itemId)?.kind === 'shore') return expandPantrySelection(['any_seafood'], appliance);
  return expandPantrySelection([], appliance);
}

export function recipeUsesItem(recipe: Recipe, itemId: string) {
  if (!Object.prototype.hasOwnProperty.call(cookingItems, itemId)) return false;
  const material = getMaterialById(Number(itemId));
  if (material && !isMaterialAllowedForAppliance(material, recipe.appliance)) return false;

  const detail = cookingDetails[recipe.name];
  if (detail) return detail.slotItems.some((slot) => slot.includes(itemId));
  if (!recipe.ingredients.length) return false;

  const item = cookingItems[itemId];
  const pantry = pantryForItem(itemId, item.name, recipe.appliance);
  return recipe.ingredients.some((slot) =>
    item.quality >= minimumQuality[slot.quality] && slot.accepts.some((accepted) => pantry.has(accepted)));
}

export function relatedRecipes(recipe: Recipe) {
  const itemIds = new Set(cookingDetails[recipe.name]?.slotItems.flat() ?? []);
  const accepts = new Set(recipe.ingredients.flatMap((slot) => slot.accepts));
  return RECIPES.filter((candidate) => candidate.id !== recipe.id).map((candidate) => {
    const items = new Set(cookingDetails[candidate.name]?.slotItems.flat() ?? []);
    const common = [...itemIds].filter((id) => items.has(id)).length;
    const sharedSlots = candidate.ingredients.filter((slot) => slot.accepts.some((id) => accepts.has(id))).length;
    return { candidate, common, sharedSlots };
  }).filter(({ common, sharedSlots }) => common || sharedSlots)
    .sort((a, b) => b.common - a.common || b.sharedSlots - a.sharedSlots)
    .slice(0, 12)
    .map(({ candidate }) => candidate);
}

export const MIRACLE_FEAST_TOP_COUNT = 6;

const miracleFeastByTag = new Map<string, Recipe>(
  RECIPES.filter((recipe) => recipe.category === 'miracle' && recipe.tags.length > 0)
    .map((recipe) => [recipe.tags[0], recipe]),
);

const miracleSourceCategoryRank: Partial<Record<Recipe['category'], number>> = {
  simple: 0,
  signature: 1,
  banquet: 2,
  free: 3,
  secret: 4,
};

function compareMiracleSource(a: Recipe, b: Recipe): number {
  const zeroRareDiff = Number(!isZeroRareRecipe(a)) - Number(!isZeroRareRecipe(b));
  if (zeroRareDiff !== 0) return zeroRareDiff;
  const catDiff = (miracleSourceCategoryRank[a.category] ?? 9) - (miracleSourceCategoryRank[b.category] ?? 9);
  if (catDiff !== 0) return catDiff;
  const countDiff = a.ingredients.length - b.ingredients.length;
  if (countDiff !== 0) return countDiff;
  const levelDiff = (cookingDetails[a.name]?.level ?? 99) - (cookingDetails[b.name]?.level ?? 99);
  if (levelDiff !== 0) return levelDiff;
  const specificA = a.ingredients.filter((slot) => !slot.isCategory).length;
  const specificB = b.ingredients.filter((slot) => !slot.isCategory).length;
  if (specificA !== specificB) return specificA - specificB;
  return (b.stamina ?? 0) - (a.stamina ?? 0);
}

/** 可概率触发指定奇迹盛宴的常规菜谱（按低门槛、无稀有食材优先排序） */
export function miracleFeastSourceRecipes(recipe: Recipe): Recipe[] {
  if (recipe.category !== 'miracle') return [];
  const styleTag = recipe.tags[0];
  if (!styleTag) return [];
  return RECIPES
    .filter(
      (candidate) =>
        candidate.category !== 'miracle' &&
        candidate.category !== 'mysterious' &&
        candidate.tags.includes(styleTag),
    )
    .sort(compareMiracleSource);
}

/** 常规菜谱在烹饪 Lv.4+ 时对应可概率触发的奇迹盛宴 */
export function miracleFeastForRecipe(recipe: Recipe): Recipe | null {
  if (recipe.category === 'miracle' || recipe.category === 'mysterious') return null;
  for (const tag of recipe.tags) {
    const feast = miracleFeastByTag.get(tag);
    if (feast) return feast;
  }
  return null;
}

// 食材标签来自食谱的槽位。可用食材逐个判断，可替换同一槽位的几种食材不一定能同时放进一锅。
const dietaryTags = new Set(['荤菜', '素菜', '荤素菜']);
const pantryIds = new Set(PANTRY_OPTIONS.map(option => option.id));
const itemIds = Object.keys(cookingItems);

function tagsOf(recipe: Recipe) {
  const ingredients = recipe.ingredients.flatMap(slot => [...expandPantrySelection(slot.accepts, recipe.appliance)]);
  const detail = cookingDetails[recipe.name];
  return {
    category: [recipe.category],
    appliance: [recipe.appliance],
    quality: [recipe.quality],
    buff: [recipe.buffFamily],
    level: [detail?.unlockKind === 'level' && detail.level != null ? String(detail.level) : 'other'],
    dish: recipe.tags.filter(tag => !dietaryTags.has(tag)),
    diet: recipe.tags.filter(tag => dietaryTags.has(tag)),
    ingredient: [...new Set(ingredients.filter(id => pantryIds.has(id)))],
    item: itemIds.filter(id => recipeUsesItem(recipe, id)),
    ordinary: isZeroRareRecipe(recipe) ? ['yes'] : [],
  };
}

const cachedTags = new WeakMap<Recipe, ReturnType<typeof tagsOf>>();

/** 只缓存食谱资料。厨具、品质、可用食材等都与当前查看的账号无关。 */
export function recipeTags(recipe: Recipe) {
  let tags = cachedTags.get(recipe);
  if (!tags) {
    tags = tagsOf(recipe);
    cachedTags.set(recipe, tags);
  }
  return tags;
}
