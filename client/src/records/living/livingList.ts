import { CRAFT_WAY, livingWays, type LivingCatalog, type LivingItem } from '@/catalog/livingCatalog';
import { matchesLivingQuery } from '@/catalog/livingTags';
/** 愿望单和制作清单对照背包时只看同款成品，不看收集标记或友邻版。 */
import { certainCount, heldCount, type Inventory } from '@/records/inventory';

/** 确定还差几件，0 表示足够。数量不明时不提示足够，导入也不抵扣。 */
export function livingShortfall(inventory: Inventory | null, { id, count }: { id: string; count: number }): number | null {
  const held = certainCount(heldCount(inventory, id));
  return held === null ? null : Math.max(0, count - held);
}

export const livingSummary = (entries: readonly { count: number }[]) => ({
  kinds: entries.length, pieces: entries.reduce((total, entry) => total + entry.count, 0),
});

/** 愿望单可添加所有来源，制作队列只接受有配方的家具。 */
export function livingCandidates(
  catalog: LivingCatalog, mode: 'wish' | 'craft', query: string, language: string, listed: ReadonlySet<string>,
): LivingItem[] {
  const text = query.trim();
  return catalog.items.filter(item =>
    (mode === 'wish' || livingWays(item).includes(CRAFT_WAY)) && !listed.has(String(item.id)) && matchesLivingQuery(item, text, language));
}
