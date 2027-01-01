import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { lastRead } from '@/records/account';
import { isMarked, matchesProgress } from '@/records/marks';
import { useHandbookMarks } from '@/records/marks/store';
import { handbookName } from '@/catalog/gameNames';
import { filterNeighbors, neighborById, neighborHandbook } from '@/catalog/handbookNeighbors';
import { metNeighbors } from '@/records/neighbors';
import { useNeighborRecord } from '@/records/neighbors/store';
import type { ProgressFilter } from '@/components/ui/HandbookUI';

export function useNeighborBrowser(
  open: boolean, isPage: boolean, language: string, initialNeighborId?: string | null, jumpSeq?: number,
) {
  const { t } = useTranslation();
  const [id, setId] = useState(initialNeighborId);
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<ProgressFilter>('all');
  const { marked, unmarked, notice, toggle, markWithUndo: mark, accountKey } = useHandbookMarks(neighborHandbook, open);

  const record = useNeighborRecord(lastRead);
  const loadRecord = useNeighborRecord((state) => state.load);
  useEffect(() => {
    if (open) void loadRecord();
  }, [open, loadRecord]);
  const known = useMemo(() => metNeighbors(marked, record, unmarked), [marked, record, unmarked]);

  const lastAppliedJumpSeqRef = useRef<number>(0);
  const initializedModalRef = useRef(false);

  useEffect(() => {
    if (!open) return;
    if (isPage && jumpSeq !== undefined) {
      if (jumpSeq === 0 || jumpSeq === lastAppliedJumpSeqRef.current) return;
      lastAppliedJumpSeqRef.current = jumpSeq;
    } else if (!isPage) {
      if (initializedModalRef.current) return;
      initializedModalRef.current = true;
    }
    if (initialNeighborId !== undefined) {
      setId(initialNeighborId);
    }
  }, [open, isPage, jumpSeq, initialNeighborId]);

  const neighbor = id ? neighborById.get(id) : undefined;
  const visible = filterNeighbors(query).filter((item) => matchesProgress(mode, known.certain.has(item.id) || isMarked(known.met, item.id)));
  function toggleNeighbor(neighborId: string) {
    const item = neighborById.get(neighborId);
    if (item) void toggle(neighborId, {
      inferred: known.certain.has(neighborId),
      message: t('handbook.metChangedItem', { name: handbookName(item.names, language) }),
    });
  }
  return { neighbor, select: setId, query, setQuery, mode, setMode, visible, known, record, notice, mark, accountKey: unmarked ? accountKey : undefined, toggleNeighbor };
}
