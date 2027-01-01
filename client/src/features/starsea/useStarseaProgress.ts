import { useTranslation } from 'react-i18next';
import { useProgressBatch } from '@/components/items/ProgressBatch';
import type { ChestMark } from './IsletChest';
import { caughtProgress, isMarked } from '@/records/marks';
import { useHandbookMarks, useMarks } from '@/records/marks/store';
import { countText } from '@/utils/uiText';
import { handbookName } from '@/catalog/gameNames';
import { creatureHandbook } from '@/catalog/handbookCreatures';
import { chestHandbook, chestIsletIds, getIsletChestCard, getIsletCreatureIds, isletById, isletHandbook, type Islet } from '@/catalog/handbookStarsea';

const isletIds = [...isletHandbook.ids];

export function useStarseaProgress(open: boolean, locale: string) {
  const { t } = useTranslation();
  // 只记星屿去没去过；批量标记也只改这一份，不会把岛上的生物记成已收集
  const { marked: owned, notice, toggle, mark, accountKey, markBatch } = useHandbookMarks(
    isletHandbook,
    open,
    (isletId) => {
      const islet = isletById.get(isletId);
      return islet ? handbookName(islet.names, locale) : undefined;
    },
  );
  const batch = useProgressBatch(accountKey, owned, markBatch);
  // 生物的收集标记在这一页只看不改，标星屿去过不会动它
  const caught = useMarks(creatureHandbook);
  const chests = useHandbookMarks(chestHandbook, open);
  const opened = chests.marked;
  const chestOf = (id: string): ChestMark | undefined =>
    chestIsletIds.has(id)
      ? { opened: isMarked(opened, id), onToggle: () => chests.toggle(id), card: getIsletChestCard(id) }
      : undefined;
  /** 卡片上岛上生物收集了几种（按生物图鉴的记录，同一种只算一次） */
  const caughtLabel = (item: Islet) => {
    const progress = caughtProgress(getIsletCreatureIds(item), caught);
    return progress.count > 0 ? t('handbook.isletCaught', { ...progress, caught: countText(progress.caught) }) : t('handbook.isletCaughtNone');
  };
  /** 去过没有；不知道时写「—」 */
  const visitedText = (visited: boolean | null) => (visited === null ? countText(null) : t(visited ? 'handbook.visited' : 'handbook.notVisited'));
  /** 列表「生物」一栏窄，只写「已收集 / 总数」，没有图鉴条目写「—」；完整说明放在悬停提示里 */
  const caughtShort = (item: Islet) => {
    const progress = caughtProgress(getIsletCreatureIds(item), caught);
    return progress.count > 0 ? `${countText(progress.caught)} / ${progress.count}` : '—';
  };

  return {
    owned, notice, toggle, mark, caught, opened, chestOf, caughtLabel, caughtShort, visitedText, batch, isletIds,
  };
}
