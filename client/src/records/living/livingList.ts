import { CRAFT_WAY, livingWays, type LivingCatalog, type LivingItem } from '@/catalog/livingCatalog';
import { matchesLivingQuery } from '@/catalog/livingTags';
/** 愿望单和制作清单对照背包时只看同款成品，不看收集标记或友邻版。 */
import { countedLevels, type Inventory } from '@/records/inventory';

/** 同款成品没有星级。只抵扣已点清的件数，旧数和只认出图标的格子都不抵扣。
 * 未知底数上做出的成品也可抵扣，此时还要做的件数是上限。 */
export function livingNeed(inventory: Inventory | null, { id, count }: { id: string; count: number }) {
  const [held] = countedLevels(inventory, id);
  const need = Math.max(0, count - held.count);
  return { need, exact: held.settled || need === 0 };
}

/** 生成待补清单。保留原行的图鉴资料，目标和预设都不回写。 */
export function missingLiving<T extends { id: string; count: number }>(entries: readonly T[], inventory: Inventory | null): T[] {
  return entries.flatMap(entry => {
    const { need } = livingNeed(inventory, entry);
    return need ? [{ ...entry, count: need }] : [];
  });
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
