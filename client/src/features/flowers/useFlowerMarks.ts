import { flowerKey, getAllBaseFlowerKeys, getFamilyColorTiers, type FlowerColorId, type FlowerFamilyId } from '@/catalog/flowerHybrid';
import { flowerHandbook } from '@/catalog/handbookFlowers';
import { useProgressBatch } from '@/components/items/ProgressBatch';
import { ticked, useEditableMarks } from '@/records/marks/store';

/** 收集了哪些花色，和在这一页上怎么改：一种，几种，整个花系，全部退回基础花色 */
export function useFlowerMarks(open: boolean) {
  const { marked: owned, setMarked, mark, accountKey, notice } = useEditableMarks(flowerHandbook, open);

  const batch = useProgressBatch(accountKey, owned, mark);
  const toggleOwned = (family: FlowerFamilyId, color: FlowerColorId) => {
    const key = flowerKey(family, color);
    setMarked((prev) => ticked(prev, [key], !prev.has(key)));
  };
  const markOwned = (keys: readonly string[], checked: boolean) => setMarked((prev) => ticked(prev, keys, checked));
  const resetOwned = () => setMarked(new Set(getAllBaseFlowerKeys()));
  const setFamilyOwnedAll = (family: FlowerFamilyId, selectAll: boolean) => {
    const tiers = getFamilyColorTiers(family);
    setMarked((prev) => {
      const next = new Set(prev);
      for (const tier of tiers) {
        const key = flowerKey(family, tier.color);
        if (selectAll || tier.generation === 0) next.add(key);
        else next.delete(key);
      }
      return next;
    });
  };

  return { owned, batch, toggleOwned, markOwned, resetOwned, setFamilyOwnedAll, notice };
}
