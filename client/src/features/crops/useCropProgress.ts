import { useState } from 'react';
import { useProgressBatch } from '@/components/items/ProgressBatch';
import { cropHandbook } from '@/catalog/handbookCrops';
import { useCropNotes } from '@/records/cropNotes/store';
import { ticked, useEditableMarks } from '@/records/marks/store';

const fruitIds = [...cropHandbook.ids];

/** 收集了哪些果实，和玩家自己记的种植等级、果王保底 */
export function useCropProgress(open: boolean) {
  const [codexPanel, setCodexPanel] = useState<'forms' | 'levels' | null>(null);
  const { marked: ownedFruits, setMarked: setOwnedFruits, mark, accountKey, notice } = useEditableMarks(cropHandbook, open);
  const batch = useProgressBatch(accountKey, ownedFruits, mark);
  const { plantingLevel, pityCount, setLevel, setPity } = useCropNotes();
  const toggleOwnedFruit = (fruitId: number) => {
    setOwnedFruits((prev) => ticked(prev, [fruitId], !prev.has(fruitId)));
  };

  return {
    codexPanel,
    togglePanel: (id: 'forms' | 'levels') => setCodexPanel(panel => panel === id ? null : id),
    /** 收集了哪些果实；null 是还不知道 */
    ownedFruits,
    fruitIds,
    plantingLevel,
    pityCount,
    notice,
    toggleOwnedFruit,
    accountKey,
    batch,
    setLevel,
    setPity,
  };
}
