import { useTranslation } from 'react-i18next';
import { Sparkles } from 'lucide-react';
import { APPLIANCE_ICON_MAP } from './RecipeCards';
import { HandbookProgress, ProgressGrid } from '@/components/items/HandbookProgress';
import { ProgressBatchButton, useProgressBatch } from '@/components/items/ProgressBatch';
import type { Marked } from '@/records/marks';
import {
  COOKING_APPLIANCES,
  RECIPES,
  DISH_CATEGORIES,
  getApplianceLabel,
  getCategoryLabel,
  isZeroRareRecipe,
} from '@/catalog/recipes';
import { markDishes, useCookingRecordStore } from '@/records/cooking/store';

const allRecipes = RECIPES.map(recipe => recipe.id);
const basics = RECIPES.filter(isZeroRareRecipe).map(recipe => recipe.id);
const groups = DISH_CATEGORIES.map(({ id }) => {
  const dishes = RECIPES.filter(recipe => recipe.category === id);
  return { id, icon: dishes[0]?.name, ids: dishes.map(recipe => recipe.id) };
});

export function CookingRecipeCollection({ owned }: { owned: Marked }) {
  const { t } = useTranslation();
  const accountKey = useCookingRecordStore((state) => state.record?.accountKey);
  const batch = useProgressBatch(accountKey, owned, markDishes);
  return (
    <HandbookProgress key={accountKey} label={t('handbook.recipeCollectionPill')} marked={owned} total={RECIPES.length} batch={batch} ids={allRecipes}>
      {marked => <section className="space-y-3" data-cooking-collection>
        <ProgressGrid batch={batch} heading={t('cookingWorkbench.appliance')} columns={4} marked={marked}
          rows={COOKING_APPLIANCES.map(({ id }) => {
            const icon = APPLIANCE_ICON_MAP[id];
            return { id, label: id === 'any' ? t('cookingWorkbench.applianceAnyCard') : getApplianceLabel(id),
              icon: icon ? <img src={icon} alt="" className="size-8 object-contain" /> : <Sparkles size={20} />,
              ids: RECIPES.filter(recipe => recipe.appliance === id).map(recipe => recipe.id) };
          })} />
        <div className="border-t border-border pt-3">
          <ProgressGrid batch={batch} heading={t('cookingWorkbench.category')} columns={2} marked={marked} rows={groups.map(group => ({
            ...group, label: getCategoryLabel(group.id),
          }))} />
        </div>
        <ProgressBatchButton batch={batch} ids={basics} label={t('cookingWorkbench.selectZeroRare')}
          selectLabel={t('cookingWorkbench.selectZeroRare')} />
      </section>}
    </HandbookProgress>
  );
}
