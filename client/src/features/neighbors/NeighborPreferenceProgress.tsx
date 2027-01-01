import { useTranslation } from 'react-i18next';
import { handbookName } from '@/catalog/gameNames';
import { HandbookItemIcon } from '@/components/items/HandbookItemIcon';
import { HandbookProgress, ProgressGrid } from '@/components/items/HandbookProgress';
import { useProgressBatch } from '@/components/items/ProgressBatch';
import { markPreferences } from '@/flows/neighborPreferences';
import type { Marked } from '@/records/marks';
import { preferenceGroups, preferenceIds, unlockedPreferences } from '@/records/neighbors';
import { useNeighborRecord } from '@/records/neighbors/store';

export function NeighborPreferenceProgress({ met, accountKey, language }: {
  met: Marked;
  accountKey?: string;
  language: string;
}) {
  const { t } = useTranslation();
  const record = useNeighborRecord(state => state.record);
  const unlocked = met && record && record.accountKey === accountKey ? unlockedPreferences(met, record) : null;
  const batch = useProgressBatch(accountKey, unlocked, markPreferences, t('handbook.preferenceBatchHint'));
  return (
    <HandbookProgress label={t('handbook.preferenceProgress')} marked={unlocked}
      total={preferenceIds.length} ids={preferenceIds} batch={batch}>
      {marked => <ProgressGrid marked={marked} columns={2} batch={batch}
        rows={preferenceGroups.map(({ neighbor: { id, names }, ids }) => ({
          id, ids,
          label: handbookName(names, language),
          unknown: met?.has(id) && !record?.found[id],
          icon: <HandbookItemIcon name={names['zh-CN']} size={32} rounded className={met?.has(id) ? '' : 'opacity-50 grayscale'} />,
        }))} />}
    </HandbookProgress>
  );
}
