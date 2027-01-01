import { useTranslation } from 'react-i18next';
import { Plus, RotateCcw } from 'lucide-react';
import { PlanButton } from '@/components/items/PlanButton';
import { CollectIconHint } from '@/components/items/CollectIcon';
import { RecipeGridCard, RecipeList, type HighlightedValue } from './RecipeCards';
import { CookingRecipeFilters } from './CookingRecipeFilters';
import { RecipeStatusControl } from './CookingRecipeStatus';
import { matchingRecipes } from '@/records/recipeFilters';
import type { RecipeFilterState } from './useRecipeFilters';
import { useItemName } from '@/components/items/useItemName';
import type { Recipe } from '@/catalog/recipes';
import { recipeById } from '@/catalog/handbookCooking';
import type { RecipeSortMode } from '@/catalog/recipeValue';
import { AUTO_COOK_MAX_DISHES, dishesToAdd } from '@/records/cookingPlan';
import { useExplorePlanStore } from '@/records/cookingPlan/store';
import type { RecipeStatuses } from '@/records/recipeStatus';

/** The number a card stresses while the list is sorted by it */
const HIGHLIGHTS: Partial<Record<RecipeSortMode, HighlightedValue>> = { efficiency_desc: 'efficiency', profit_desc: 'profit' };

function ExploreAllButton({ recipes }: { recipes: readonly Recipe[] }) {
  const { t } = useTranslation();
  const count = useExplorePlanStore((state) => dishesToAdd(state.plan.entries, recipes).length);
  return (
    <div className="flex flex-wrap items-center gap-2 text-caption text-text-secondary" data-explore-add-all>
      <button
        type="button"
        disabled={count === 0}
        onClick={() => useExplorePlanStore.getState().atLeast(recipes.map(({ id }) => ({ recipe: id })))}
        className="mp-btn mp-btn-sm"
      >
        <Plus className="h-3.5 w-3.5 shrink-0" />
        {t('cookingWorkbench.exploreAddAll', { count })}
      </button>
      <span>{t('cookingWorkbench.exploreAddAllHint', { max: AUTO_COOK_MAX_DISHES })}</span>
    </div>
  );
}

export function CookingHandbook({ filterState, statuses, onOpen, onToggleOwned }: {
  filterState: RecipeFilterState;
  statuses: RecipeStatuses;
  onOpen: (recipeId: string) => void;
  onToggleOwned: (recipeId: string) => void;
}) {
  const { t } = useTranslation();
  const itemName = useItemName();
  const { filters, change, reset, layout } = filterState;
  const recipes = matchingRecipes(filters, statuses);
  const highlight = HIGHLIGHTS[filters.sortBy] ?? null;
  const collection = { owned: statuses.owned, onToggle: onToggleOwned };
  const statusControl = (recipeId: string) => <RecipeStatusControl recipeId={recipeId} {...statuses.of(recipeId)} compact />;
  const planButton = (recipe: Recipe) => <PlanButton recipe={recipe} info={statuses.of(recipe.id).info} />;

  return (
    <>
      <CookingRecipeFilters filterState={filterState} statuses={statuses} />

      {filters.itemId && (
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => change({ itemId: null })} className="mp-dex-chip active">
            <span>{itemName(filters.itemId)} ×</span>
          </button>
        </div>
      )}

      {/* 料理记录没读到时，列表照样列出所有的菜，不能拿去全加 */}
      {filters.exploreOnly && statuses.owned && recipes.length > 0 && <ExploreAllButton recipes={recipes} />}

      <CollectIconHint known={collection.owned !== null && recipes.length > 0}>
        {t('handbook.collectIconHint', { state: t('handbook.labels.owned') })}
      </CollectIconHint>
      {recipes.length === 0 ? (
        <div className="flex-1 min-h-[220px] flex flex-col items-center justify-center gap-3 rounded-md border border-dashed border-border bg-bg-elevated p-8 text-center">
          <p className="text-sm font-medium text-text-secondary">
            {t('cookingWorkbench.noMatch')}
          </p>
          <button type="button" onClick={() => reset()} className="mp-btn mp-btn-sm">
            <RotateCcw className="h-3.5 w-3.5" />
            {t('cookingWorkbench.clearFilters')}
          </button>
        </div>
      ) : layout === 'grid' ? (
        <div
          data-cooking-grid="true"
          className="grid grid-cols-[repeat(auto-fill,minmax(285px,1fr))] gap-3 items-stretch"
        >
          {recipes.map((recipe) => (
            <RecipeGridCard
              key={recipe.id}
              recipe={recipe}
              onOpen={() => onOpen(recipe.id)}
              collection={collection}
              statusSlot={statusControl(recipe.id)}
              actionSlot={planButton(recipe)}
              highlight={highlight}
            />
          ))}
        </div>
      ) : (
        <RecipeList
          recipes={recipes}
          highlight={highlight}
          onOpen={onOpen}
          collection={collection}
          renderStatus={(recipeId) => (
            <>
              {statusControl(recipeId)}
              {planButton(recipeById.get(recipeId)!)}
            </>
          )}
        />
      )}
    </>
  );
}
