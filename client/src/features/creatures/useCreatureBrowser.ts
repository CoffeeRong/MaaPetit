import { useEffect, useMemo, useState } from 'react';
import { browseCreatures, changeCreatureView, refreshCreatureView, scenarioOf, summarizeCreaturePool, type CreatureView } from '@/records/creaturePlan';
import { emptySelection, replaceRow } from '@/records/handbookFilters';
import { handbookName } from '@/catalog/gameNames';
import { creatureAreas, creatureCatalog, creatureInArea, type CreatureSeason } from '@/catalog/handbookCreatures';
import { islets } from '@/catalog/handbookStarsea';
import type { Marked } from '@/records/marks';
import { useCreatureClock } from './useCreatureClock';

const PAGE_SIZE = 36;

export function areaForCreature(id: string | null | undefined, season: CreatureSeason | null = null) {
  const target = id ? creatureCatalog(season).get(id) : undefined;
  return target && creatureAreas.find((area) => creatureInArea(target, area));
}

function initialView(season: CreatureSeason, id?: string | null): CreatureView {
  const area = areaForCreature(id, season);
  return {
    selection: area ? replaceRow(emptySelection(), 'area', [area]) : emptySelection(),
    now: false, query: '', sort: 'default',
  };
}

export function useCreatureBrowser(open: boolean, language: string, owned: Marked, radiant: Marked, initialCreatureId?: string | null) {
  const { currentSeason, liveTime } = useCreatureClock(open);
  const [page, setPage] = useState(0);
  const [view, setView] = useState(() => initialView(currentSeason, initialCreatureId));
  useEffect(() => setView(previous => refreshCreatureView(previous, currentSeason)), [currentSeason]);
  const sortedIslets = useMemo(() => [...islets].sort((a, b) =>
    handbookName(a.names, language).localeCompare(handbookName(b.names, language), language)), [language]);
  const result = useMemo(() => browseCreatures(view, owned, currentSeason, liveTime, radiant), [view, owned, currentSeason, liveTime, radiant]);
  const filters = useMemo(() => scenarioOf(view, currentSeason, liveTime), [view, currentSeason, liveTime]);
  const visible = result.found;
  const poolSummary = summarizeCreaturePool(visible, owned);
  const maxPage = Math.max(0, Math.ceil(visible.length / PAGE_SIZE) - 1);
  const shownPage = Math.min(page, maxPage);
  const pageItems = visible.slice(shownPage * PAGE_SIZE, (shownPage + 1) * PAGE_SIZE);
  useEffect(() => setPage(0), [view, view.now && liveTime, currentSeason]);

  return {
    view, result, filters, currentSeason, liveTime, sortedIslets,
    change: (patch: Partial<CreatureView>) => setView(prev => {
      const next = { ...prev, ...patch };
      // Undo may restore a snapshot taken in the previous season.
      return patch.selection ? refreshCreatureView(next, currentSeason) : next;
    }),
    select: (selection: CreatureView['selection'], key: string, removing?: boolean) => setView(prev => changeCreatureView(prev, selection, key, currentSeason, removing)),
    visible, poolSummary, pageItems, maxPage, shownPage, setPage,
  };
}
