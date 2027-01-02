/** Where the player is in the workbench: which tab is open, and which dish over it. Another page may lead to a dish */
import { useEffect, useRef, useState } from 'react';
import { recipeById } from '@/catalog/handbookCooking';

export type CookingTab = 'recipes' | 'inventory' | 'autoCook' | 'explore' | 'food';

/** `jumpSeq` goes up with every jump to this page from another one, so that the same dish can be asked for again */
export function useRecipeNavigation(open: boolean, isPage: boolean, initialRecipeId?: string | null, jumpSeq?: number) {
  const [tab, setTab] = useState<CookingTab>('recipes');
  /** 打开着的菜和它前面依次点过来的几道，最后一道显示着 */
  const [detailStack, setDetailStack] = useState<readonly string[]>(initialRecipeId ? [initialRecipeId] : []);
  const detailRecipe = recipeById.get(detailStack[detailStack.length - 1] ?? '');
  const previousDetailRecipe = recipeById.get(detailStack[detailStack.length - 2] ?? '');

  const openDetail = (id: string) => setDetailStack([id]);
  /** 从一道菜点到另一道；点回来的那道就是退一步 */
  const pushDetail = (id: string) => setDetailStack((stack) => {
    if (stack[stack.length - 1] === id) return stack;
    return stack[stack.length - 2] === id ? stack.slice(0, -1) : [...stack, id];
  });
  const popDetail = () => setDetailStack((stack) => stack.slice(0, -1));
  const closeDetail = () => setDetailStack([]);
  const openTab = (next: CookingTab) => {
    closeDetail();
    setTab(next);
  };

  const lastAppliedJumpSeqRef = useRef<number>(0);
  const initializedModalRef = useRef(false);

  useEffect(() => {
    if (!open) return;
    if (isPage && jumpSeq !== undefined) {
      if (jumpSeq === 0 || jumpSeq === lastAppliedJumpSeqRef.current) return;
      lastAppliedJumpSeqRef.current = jumpSeq;
    } else if (!isPage) {
      if (initializedModalRef.current) return;
      initializedModalRef.current = true;
    }
    setDetailStack(initialRecipeId ? [initialRecipeId] : []);
    if (initialRecipeId) setTab('recipes');
  }, [open, isPage, jumpSeq, initialRecipeId]);

  return { tab, openTab, detailRecipe, previousDetailRecipe, openDetail, pushDetail, popDetail, closeDetail };
}
