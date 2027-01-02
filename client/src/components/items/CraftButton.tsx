import { Check, Plus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useCraftRun } from '@/flows/craftQueue';
import { useCraftQueueStore } from '@/records/craftQueue/store';
import { useWishlistStore } from '@/records/wishlist/store';
import { MAX_CRAFT_KINDS, queuedPieces } from '@/records/craftQueue';
import type { LivingItem } from '@/catalog/livingCatalog';
import { livingButton } from './livingCardInfo';

/**
 * 「+ 自动制作」：把能自己做的家具加进制作队列，已在队列里时显示「✓ 自动制作」，再点一下移出，和菜谱卡片上的
 * 「+ 自动做菜」一样。愿望单里写了几件就加几件，否则加一件，件数在「自动制作」页签里改。做不了的不显示。
 * 给了 count 时要这么多件：队列里不到的不算加好，点一下补足。
 */
export function CraftButton({ item, name, count }: { item: LivingItem; name: string; count?: number }) {
  const { t } = useTranslation();
  const id = String(item.id);
  const queued = useCraftQueueStore((state) => queuedPieces(state.entries, id));
  const full = useCraftQueueStore((state) => state.entries.length >= MAX_CRAFT_KINDS) && !queued;
  const busy = useCraftRun((state) => state.busy);
  const wished = useWishlistStore(({ record }) => record?.wishes[id]?.count ?? 1);
  if (!item.craft || (count === 0 && !queued)) return null;
  const pieces = count ?? wished;
  const added = queued >= (count ?? 1);
  const tip = busy ? t('craftQueue.busyTip')
    : added ? t('craftQueue.addedTip', { count: queued })
      : full ? t('craftQueue.full', { count: MAX_CRAFT_KINDS })
        : t('craftQueue.addTip', { count: pieces });
  const toggle = () => {
    const { atLeast, remove } = useCraftQueueStore.getState();
    if (added) remove(id);
    else atLeast([{ id, count: pieces }]);
  };
  return (
    <button
      type="button"
      aria-pressed={added}
      aria-label={`${tip} · ${name}`}
      data-mp-tooltip={tip}
      data-craft-toggle={queued}
      disabled={busy || (!added && full)}
      onClick={toggle}
      className={livingButton(added)}
    >
      {added ? <Check className="w-3 h-3 shrink-0" /> : <Plus className="w-3 h-3 shrink-0" />}
      <span>{t('craftQueue.tab')}{count !== undefined && count > 1 && ` ×${count}`}</span>
    </button>
  );
}
