import { useState } from 'react';
import type { HandbookLayout } from '@/components/ui/HandbookUI';
import { emptySelection, replaceRow } from '@/records/handbookFilters';
import { NO_FILTERS, type RecipeFilters } from '@/records/recipeFilters';

/** 切换页签或打开详情时保留筛选。清空筛选与按食材查菜都保留排序和视图。 */
export function useRecipeFilters(noStock: boolean) {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [layout, setLayout] = useState<HandbookLayout>('grid');
  const change = (patch: Partial<RecipeFilters>) => setFilters(current => ({ ...current, ...patch }));

  // 只有确认当前账号从未记录食材，才沿用原逻辑撤下库存条件。读取中或读取失败时保留。
  if (noStock && filters.value.tags.stock) change({ value: replaceRow(filters.value, 'stock') });
  return {
    filters,
    change,
    byIngredient: (itemId: string) => change({ query: '', value: replaceRow(emptySelection(), 'item', [itemId]) }),
    layout,
    setLayout,
  };
}
export type RecipeFilterState = ReturnType<typeof useRecipeFilters>;
