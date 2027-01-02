/** 愿望单与制作预设共用一个导入入口。打开时取一份快照，确认后只写制作队列。 */
import { useCraftRun } from './craftQueue';
import { missingCrafts, sameCrafts, type CraftBatch } from '@/records/craftQueue';
import { useCraftQueueStore } from '@/records/craftQueue/store';
import { useBackpack } from '@/records/inventory/store';
import { useWishlistStore } from '@/records/wishlist/store';

export interface CraftImport {
  seen: CraftBatch;
  entries: CraftBatch;
  /** 预设留在设备上，不属于特定账号。 */
  account?: string;
  missing?: CraftBatch;
}

export function prepareWishImport(account: string, entries: CraftBatch): CraftImport {
  const backpack = useBackpack.getState().record;
  const missing = backpack?.accountKey === account ? missingCrafts(entries, backpack.inventory) : entries;
  return { account, entries, seen: useCraftQueueStore.getState().entries, missing: sameCrafts(entries, missing) ? undefined : missing };
}

export async function importCrafts(source: CraftImport, selected: CraftBatch, replace: boolean): Promise<boolean> {
  if (useCraftRun.getState().busy) return false;
  if (source.account !== undefined) {
    if (source.account !== useWishlistStore.getState().record?.accountKey) return false;
    const fresh = prepareWishImport(source.account, source.entries);
    if (!sameCrafts(fresh.missing ?? fresh.entries, source.missing ?? source.entries)) return false;
  }
  return useCraftQueueStore.getState().importBatch(source.seen, selected, replace);
}
