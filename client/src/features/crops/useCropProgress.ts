import { useState } from 'react';
import { CROP_CATALOG } from '@/catalog/cropPlanting';
import { cropHandbook } from '@/catalog/handbookCrops';
import { useCropNotes } from '@/records/cropNotes/store';
import { ticked, useEditableMarks } from '@/records/marks/store';

/** 收集了哪些果实，和玩家自己记的种植等级、果王保底 */
export function useCropProgress(open: boolean) {
  const [codexPanel, setCodexPanel] = useState<'forms' | 'levels' | null>(null);
  const { marked: ownedFruits, setMarked: setOwnedFruits, notice } = useEditableMarks(cropHandbook, open);
  const { plantingLevel, pityCount, setLevel, setPity } = useCropNotes();
  const toggleOwnedFruit = (fruitId: number) => {
    setOwnedFruits((prev) => ticked(prev, [fruitId], !prev.has(fruitId)));
  };

  const toggleWholeCropOwned = (seedId: number, markAll: boolean) => {
    const crop = CROP_CATALOG.find(c => c.seedId === seedId);
    if (!crop) return;
    setOwnedFruits((prev) => ticked(prev, crop.fruits.map(({ id }) => id), markAll));
  };

  return {
    codexPanel,
    togglePanel: (id: 'forms' | 'levels') => setCodexPanel(panel => panel === id ? null : id),
    /** 收集了哪些果实；null 是还不知道 */
    ownedFruits,
    totalFruitsCount: cropHandbook.ids.size,
    plantingLevel,
    pityCount,
    notice,

    toggleOwnedFruit,
    toggleWholeCropOwned,
    clearOwned: ownedFruits?.size ? () => setOwnedFruits(new Set()) : undefined,
    setLevel,
    setPity,
  };
}
