import { useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { useTranslation } from 'react-i18next';
import { ChevronLeft, ChevronRight, RefreshCw, Trees } from 'lucide-react';
import { toast } from 'sonner';
import type { IslandSummary, MinimapOverridesPatch, TreeMark } from '@/island/minimapTypes';
import type { Atlas } from '@/island/useIslandAtlas';
import { terrainAccess, type CacheAccess, type CacheDecision } from '@/services/islandCacheAccess';
import { cellLabel } from '@/island/mapCoordinates';
import { markTree } from '@/island/treeReview';

type History = { scans: { id: string; time: number; tiles: number }[]; access: CacheAccess };
type Result = { island: string; trees: number; added: number; lost: number };
interface Props {
  island: IslandSummary;
  atlas: Atlas;
  selected?: string;
  select: (id?: string) => void;
  save: (patch: MinimapOverridesPatch) => Promise<void>;
  busy: boolean;
  setBusy: (value: boolean) => void;
  openCopy: (id: string) => void;
}

export default function TreeReviewPanel({ island, atlas, selected, select, save, busy, setBusy, openCopy }: Props) {
  const { t } = useTranslation();
  const [history, setHistory] = useState<History>();
  const [scan, setScan] = useState('');
  const [error, setError] = useState('');
  const [refresh, reload] = useState(0);
  const mounted = useRef(false);
  const id = island.island_id;
  const { trees, overrides } = atlas;
  const marks = overrides.tree_marks ?? {};
  const index = trees.findIndex(tree => tree.id === selected);
  const tree = trees[index];
  const count = trees.filter(item => marks[item.id]).length;
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    let active = true;
    setError('');
    invoke<History>('island_scan_workspace', { request: { action: 'treeHistory', island: id } })
      .then(data => {
        if (!active) return;
        setHistory(data);
      })
      .catch(reason => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [id, refresh]);

  function step(direction: number) {
    const next = index < 0 ? (direction > 0 ? 0 : trees.length - 1) : (index + direction + trees.length) % trees.length;
    select(trees[next]?.id);
  }
  function mark(label?: TreeMark) {
    if (tree && !busy) void save({ tree_marks: markTree(marks, tree.id, label) });
  }
  const needsAccess = !!scan && history?.access !== 'allowed';
  const expired = !!scan && !history?.scans.some(s => s.id === scan);
  const canRedetect = !!atlas.scan && (island.has_grid || (island.map_source === 'visual' && !scan))
    && !busy && !needsAccess && !expired;
  async function decide(decision: CacheDecision) {
    if (busy || history?.access !== 'ask') return;
    setBusy(true);
    try {
      const access = await terrainAccess(decision);
      if (mounted.current) setHistory({ ...history, access });
    } catch (reason) {
      if (mounted.current) setError(String(reason));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  async function redetect() {
    if (!canRedetect) return;
    setBusy(true);
    setError('');
    try {
      const result = await invoke<Result>('island_scan_workspace', { request: {
        action: 'redetectTrees', island: id, revision: island.map_revision, edits: overrides.revision, id: scan || null,
      } });
      if (!mounted.current) return;
      toast.success(t('islandMap.treeCopyReady', { ...result, name: result.island.slice(-6) }));
      openCopy(result.island);
    } catch (reason) {
      if (mounted.current) setError(String(reason));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }
  return <>
    <section>
      <h2><Trees />{t('islandMap.treeReview')} <span className="atlas-state">{count} / {trees.length}</span></h2>
      <p className="my-2 text-xs text-text-secondary">{t('islandMap.treeHint')}</p>
      <div className="flex items-center gap-1">
        <button disabled={busy || !trees.length} onClick={() => step(-1)} aria-label={t('islandMap.treePrev')}><ChevronLeft /></button>
        <select className="min-w-0 flex-1" value={tree?.id ?? ''} onChange={e => select(e.target.value || undefined)}
          disabled={busy} aria-label={t('islandMap.pickTree')}>
          <option value="">{t('islandMap.pickTree')}</option>
          {trees.map((item, i) => <option key={item.id} value={item.id}>
            {marks[item.id] === 'ignore' ? '× ' : marks[item.id] ? '✓ ' : ''}#{i+1} · {cellLabel(item, island)}
          </option>)}
        </select>
        <button disabled={busy || !trees.length} onClick={() => step(1)} aria-label={t('islandMap.treeNext')}><ChevronRight /></button>
      </div>
      {tree && <p className="my-2 text-xs text-text-secondary">{t('islandMap.treeOriginal', { species: t('islandMap.' + tree.species) })}</p>}
      <div className="mt-2 grid grid-cols-2 gap-1">
        {(['plain', 'fruit', 'ignore'] as const).map(label => <button key={label} disabled={!tree || busy}
          aria-pressed={!!tree && marks[tree.id] === label} onClick={() => mark(label)}>
          {t(label === 'ignore' ? 'islandMap.notTree' : 'islandMap.' + label)}
        </button>)}
        <button disabled={!tree || busy || !marks[tree.id]} onClick={() => mark()}>{t('islandMap.unmarkTree')}</button>
      </div>
    </section>
    <section>
      <h2>{t('islandMap.redetect')}</h2>
      {!scan && history?.scans.length ? <button className="mt-2 w-full" disabled={busy}
        onClick={() => { setScan(history.scans[0].id); setError(''); }}>
        {t('islandMap.pending')} · {new Date(history.scans[0].time).toLocaleString()}
      </button> : null}
      <div className="mt-2 flex gap-1">
        <select className="min-w-0 flex-1" aria-label={t('islandMap.source')} value={scan} disabled={busy}
          onChange={e => { setScan(e.target.value); setError(''); }}>
          <option value="">{t('islandMap.savedPano')}</option>
          {expired && <option value={scan} disabled>{t('islandMap.InvalidScan')}</option>}
          {history?.scans.map(item => <option key={item.id} value={item.id}>
            {t('islandMap.pending')} · {new Date(item.time).toLocaleString()} · {item.tiles}
          </option>)}
        </select>
        <button disabled={busy} aria-label={t('islandMap.refresh')} onClick={() => reload(i => i + 1)}><RefreshCw /></button>
      </div>
      <p className="my-2 text-xs text-text-secondary">{t(scan ? 'islandMap.rerunScanHint' : 'islandMap.rerunSavedHint')}</p>
      {needsAccess && !expired && (history?.access === 'ask' ? <div className="mb-2">
        <p className="text-xs">{t('islandMap.cacheQuestion')}</p>
        <p className="my-2 text-xs text-text-secondary">{t('islandMap.cacheNotice')}</p>
        <div className="flex gap-2">
          <button disabled={busy} onClick={() => void decide('allowed')}>{t('islandMap.cacheAllow')}</button>
          <button disabled={busy} onClick={() => void decide('denied')}>{t('islandMap.cacheDeny')}</button>
        </div>
      </div> : <p className="mb-2 text-xs text-text-secondary">{t('islandMap.CacheAccessRequired')}</p>)}
      {error && <p role="alert" className="mb-2 text-xs text-red-500">{t('islandMap.' + error, error)}</p>}
      <button className="atlas-primary w-full" disabled={!canRedetect}
        onClick={() => void redetect()}><RefreshCw />{t(busy ? 'islandMap.working' : 'islandMap.redetectCopy')}</button>
    </section>
  </>;
}
