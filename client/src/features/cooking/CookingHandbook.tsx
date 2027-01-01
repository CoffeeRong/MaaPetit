import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Plus } from 'lucide-react';
import { giftReactions, handbookReactions } from '@/catalog/giftReactions';
import { recipeById } from '@/catalog/handbookCooking';
import { RECIPES, type Recipe } from '@/catalog/recipes';
import type { RecipeSortMode } from '@/catalog/recipeValue';
import { CollectIconHint } from '@/components/items/CollectIcon';
import { GiftMatches } from '@/components/items/HandbookFilters';
import { PlanButton } from '@/components/items/PlanButton';
import { AUTO_COOK_MAX_DISHES, dishesToAdd } from '@/records/cookingPlan';
import { useExplorePlanStore } from '@/records/cookingPlan/store';
import { browseRecipes } from '@/records/recipeFilters';
import type { RecipeStatuses } from '@/records/recipeStatus';
import { CookingRecipeFilters } from './CookingRecipeFilters';
import { RecipeStatusControl } from './CookingRecipeStatus';
import { RecipeGridCard, RecipeList, type HighlightedValue } from './RecipeCards';
import type { RecipeFilterState } from './useRecipeFilters';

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

export function CookingHandbook({ filterState, statuses, known, onOpen, onToggleOwned }: {
  filterState: RecipeFilterState;
  statuses: RecipeStatuses;
  known: boolean;
  onOpen: (recipeId: string) => void;
  onToggleOwned: (recipeId: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const { filters, layout } = filterState;
  const result = useMemo(() => browseRecipes(filters, statuses, known), [filters, statuses, known, i18n.resolvedLanguage]);
  const recipes = result.found;
  const gifts = (item: Recipe) => <GiftMatches selection={filters.value} gifts={handbookReactions(item, id => giftReactions(item, id))} />;
  const highlight = HIGHLIGHTS[filters.sortBy] ?? null;
  const collection = { owned: known ? statuses.owned : null, onToggle: onToggleOwned };
  const statusControl = (recipeId: string) => <RecipeStatusControl recipeId={recipeId} {...statuses.of(recipeId)} compact />;
  const planButton = (recipe: Recipe) => known && <PlanButton recipe={recipe} info={statuses.of(recipe.id).info} />;

  return (
    <>
      <CookingRecipeFilters filterState={filterState} result={result} albumKnown={known && statuses.collected !== null} />

      {known && filters.value.tags.explore?.include.includes('yes') && recipes.length > 0 && <ExploreAllButton recipes={recipes} />}

      {!result.waiting?.length && <CollectIconHint known={known} count={recipes.length} total={RECIPES.length}>
        {result.summary && recipes.length > 0 ? <span aria-live="polite">
          {recipes.length < RECIPES.length && <>{t('filters.summary', { count: recipes.length, total: RECIPES.length })} · </>}
          {t('handbook.recipeSummary', result.summary)}
        </span> : null}
      </CollectIconHint>}
      {result.waiting?.length ? null : recipes.length === 0 ? (
        <div className="flex-1 min-h-[220px] flex flex-col items-center justify-center gap-3 rounded-md border border-dashed border-border bg-bg-elevated p-8 text-center">
          <p className="text-sm font-medium text-text-secondary">
            {t('cookingWorkbench.noMatch')}
          </p>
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
              giftSlot={gifts(recipe)}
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
              {gifts(recipeById.get(recipeId)!)}
            </>
          )}
        />
      )}
    </>
  );
}
