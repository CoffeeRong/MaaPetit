import { chestIsletIds, filterIslets } from '@/catalog/handbookStarsea';
import type { Marked } from '@/records/marks';

export function isletResults(region: string, query: string, unopenedOnly: boolean, opened: Marked) {
  const fullRegion = filterIslets(region, '');
  // 友邻偶遇的星屿都没有宝箱，那一页不显示这个筛选，也不受它影响
  const hasChests = fullRegion.some((item) => chestIsletIds.has(item.id));
  const visible = filterIslets(region, query).filter(
    // 不知道开过哪些时，这个筛选不起作用
    (item) => !hasChests || !opened || !unopenedOnly || (chestIsletIds.has(item.id) && !opened.has(item.id)),
  );
  return { hasChests, visible, fullRegion };
}

/** An unmarked chest may already have been opened in the game. */
export function chestSummary(visible: readonly { id: string }[], visited: Marked, opened: Marked) {
  if (!visited || !opened) return null;
  const chests = visible.filter(item => chestIsletIds.has(item.id));
  if (!chests.length) return null;
  return {
    total: chests.length,
    opened: chests.filter(item => opened.has(item.id)).length,
    unchecked: chests.filter(item => visited.has(item.id) && !opened.has(item.id)).length,
  };
}
