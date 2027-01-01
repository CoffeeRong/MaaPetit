import { useCallback, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { creatureHandbook, creatureRadiantHandbook } from '@/catalog/handbookCreatures';
import { notifyToast } from '@/utils/notifyToast';
import { radiantChange } from './creatureProgress';
import { marksOf } from './handbookMarks';
import { tick, useMarksStore } from './handbookMarksStore';
import { useHandbookMarks } from './useHandbookMarks';

/** Both checks use the same, current account record. A pending or failed read is not an empty list. */
export function useCreatureMarks(open: boolean) {
  const { t } = useTranslation();
  const record = useMarksStore(state => state.record);
  const account = record?.accountKey;
  const radiant = useMemo(() => record && marksOf(record, creatureRadiantHandbook).marked, [record]);

  const tickCollected = useCallback<typeof tick<string>>(async (book, difference, whose) => {
    const store = useMarksStore.getState();
    if (!store.record || whose === undefined) return false;
    // An undo can be for the previously displayed account.
    const current = store.record.accountKey === whose ? store.record
      : await store.read(whose).catch(() => null);
    if (!current || current.accountKey !== whose) return false;
    if (difference.remove.length) {
      const protectedIds = marksOf(current, creatureRadiantHandbook).marked;
      if (difference.remove.some(id => protectedIds.has(id))) {
        notifyToast('info', t('filters.sparkProtected'));
        return false;
      }
    }
    return tick(book, difference, whose);
  }, [t]);
  const collected = useHandbookMarks(creatureHandbook, open, undefined, tickCollected);

  const toggleRadiant = useCallback(async (id: string) => {
    const { record: current, change } = useMarksStore.getState();
    if (!current || current.accountKey !== account || !creatureHandbook.ids.has(id)) return;
    const edit = radiantChange(current, id);
    if (!await change(edit.change, account)) return;
    return { on: edit.on, undo: () => change(edit.undo, account) };
  }, [account]);
  return { ...collected, marked: record && collected.marked, account, radiant, toggleRadiant };
}
