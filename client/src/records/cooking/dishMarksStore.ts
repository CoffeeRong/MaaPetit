/** 一个账号标了哪些菜，记在它的料理记录里。给不显示它的人用，例如「同步万象收藏」；料理工作台自己的勾选是 `markDishes` */
import type { Marks, MarksDifference } from '@/records/marks';
import { dishChanges, dishMarks } from './collectedRecipes';
import { useCookingRecordStore } from './cookingRecordStore';

/** 现在标着哪些；读不出来就 reject */
export const readDishMarks = async (account: string): Promise<Marks<string>> => dishMarks(await useCookingRecordStore.getState().read(account));

/** 标上和去掉这些，再叫一次什么也不变；没存下就 reject，记录还是原来那份 */
export async function saveDishMarks(account: string, difference: MarksDifference<string>, unmarkBefore?: string): Promise<void> {
  const changes = dishChanges(difference);
  if (Object.keys(changes).length) await useCookingRecordStore.getState().save(account, {
    collected_recipes: changes, ...(unmarkBefore && { unmark_before: unmarkBefore }),
  });
}
