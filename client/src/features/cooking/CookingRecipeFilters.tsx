import { useTranslation } from 'react-i18next';
import {
  BUFF_FAMILIES, COOKING_APPLIANCES, DISH_CATEGORIES, DISH_QUALITIES, PANTRY_OPTIONS,
  getApplianceLabel, getBuffFamilyLabel, getBuffFamilySummary, getCategoryHint, getCategoryLabel,
  getPantryOptionLabel, getQualityLabel, getRecipeTagLabel,
} from '@/catalog/recipes';
import { HandbookFilters } from '@/components/items/HandbookFilters';
import { useItemName } from '@/components/items/useItemName';
import { useProficiencyLabel } from '@/components/items/useProficiencyLabel';
import { HandbookLayoutToggle } from '@/components/ui/HandbookUI';
import { SearchInput } from '@/components/ui/SearchInput';
import { SortControl } from '@/components/ui/SortControl';
import type { Breakdown } from '@/records/handbookFilters';
import { PROFICIENCY_LEVELS } from '@/records/recipeStatus';
import { CookingLevelInput, SyncCookingStationButton } from './CookingRecipeStatus';
import type { RecipeFilterState } from './useRecipeFilters';

const unlock = { locked: 'statusLocked', unlocked: 'statusUnlocked', unknown: 'statusUnknown', na: 'statusNotApplicable' };

function labels<T extends string>(items: readonly { id: T }[], name: (key: T) => string, hint?: (key: T) => string) {
  return {
    order: items.map(item => item.id),
    label: (id: string) => name(id as T),
    optionHint: hint && ((id: string) => hint(id as T)),
  };
}

export function CookingRecipeFilters({ filterState, result, albumKnown }: {
  filterState: RecipeFilterState;
  result: Breakdown;
  albumKnown: boolean;
}) {
  const { t } = useTranslation();
  const itemName = useItemName();
  const tier = useProficiencyLabel();
  const { filters: { query, sortBy, value }, change, layout, setLayout } = filterState;
  const levels = [...result.counts.level?.keys() ?? []].sort((a, b) => (Number(a) || Infinity) - (Number(b) || Infinity));
  return (
    <div className="mp-surface px-3.5 py-3 space-y-2.5">
      <HandbookFilters
        result={result}
        value={value}
        query={query}
        onChange={next => change({ value: next })}
        onRestore={({ value, query }) => change({ value, query })}
        toggleProps={{ 'data-cooking-filters-toggle': true }}
        search={
          <SearchInput
            className="min-w-[160px] flex-1 max-w-[260px]"
            type="text"
            value={query}
            onChange={query => change({ query })}
            placeholder={t('cookingWorkbench.searchPlaceholder')}
            clear={{ label: t('cookingWorkbench.clearSearch'), onClick: () => change({ query: '' }) }}
          />
        }
        tools={<>
          <SortControl
            ariaLabel={t('handbook.sortBy')}
            value={sortBy}
            onChange={sortBy => change({ sortBy })}
            options={[
              { value: 'default', label: t('cookingWorkbench.sortDefault') },
              { value: 'stamina_desc', label: t('cookingWorkbench.sortStamina') },
              { value: 'efficiency_desc', label: t('cookingWorkbench.sortEfficiency') },
              { value: 'profit_desc', label: t('cookingWorkbench.sortProfit') },
            ]}
          />
          <div className="ml-auto flex max-w-full flex-wrap items-center justify-end gap-2">
            <CookingLevelInput />
            <SyncCookingStationButton />
            <HandbookLayoutToggle value={layout} onChange={setLayout} />
          </div>
        </>}
        category={{ key: 'category', title: t('cookingWorkbench.category'), ...labels(DISH_CATEGORIES, getCategoryLabel, getCategoryHint) }}
        fields={[
          { key: 'progress', title: t('handbook.progress'), quickTags: true, single: true, order: ['missing', 'owned'],
            label: id => t('handbook.labels.' + id) },
          { key: 'stock', title: t('cookingWorkbench.statusCookable'), flag: true, hint: t('cookingWorkbench.statusCookableTooltip') },
          { key: 'uncooked', title: t('cookingWorkbench.statusUncooked'), flag: true,
            hint: t(albumKnown ? 'cookingWorkbench.statusUncookedFilterTooltip' : 'cookingWorkbench.statusUncookedFilterNoAlbumTooltip') },
          { key: 'explore', title: t('cookingWorkbench.exploreOnly'), flag: true, hint: t('cookingWorkbench.exploreOnlyTooltip') },
          { key: 'ordinary', title: t('cookingWorkbench.zeroRareOnly'), flag: true, hint: t('cookingWorkbench.zeroRareTooltip') },
          { key: 'quality', title: t('cookingWorkbench.quality'), ...labels(DISH_QUALITIES, getQualityLabel) },
          { key: 'appliance', title: t('cookingWorkbench.appliance'), ...labels(COOKING_APPLIANCES, getApplianceLabel) },
          { key: 'proficiency', title: t('cookingWorkbench.proficiencyFilter'), ungraded: 'none',
            order: [...PROFICIENCY_LEVELS.map(String), 'none'],
            label: id => id === 'none' ? t('filters.unrecorded') : tier(Number(id) as Parameters<typeof tier>[0]) },
          { key: 'unlock', title: t('cookingWorkbench.unlockFilter'), order: Object.keys(unlock),
            label: id => t('cookingWorkbench.' + unlock[id as keyof typeof unlock]) },
          { key: 'diet', title: t('filters.diet'), label: getRecipeTagLabel },
          { key: 'buff', title: t('cookingWorkbench.buff'), ...labels(BUFF_FAMILIES, getBuffFamilyLabel, getBuffFamilySummary) },
          { key: 'level', title: t('cookingWorkbench.levelFilter'), order: levels,
            label: id => id === 'other' ? t('cookingWorkbench.levelOther') : 'Lv.' + id },
          { key: 'dish', title: t('filters.dish'), label: getRecipeTagLabel },
          { key: 'ingredient', title: t('filters.ingredient'), multiple: true, label: id => {
            const option = PANTRY_OPTIONS.find(opt => opt.id === id);
            return option ? getPantryOptionLabel(option) : id;
          } },
          { key: 'item', title: t('filters.item'), multiple: true, label: itemName },
        ]}
      />
    </div>
  );
}
