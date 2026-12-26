import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import type { IslandSummary } from '@/island/minimapTypes';
import { defaults, reviewed, toggleSite, visibleSites, type PatrolKind, type PatrolPreview,
  type Selection, type Site, type StoredPatrol } from './patrol';

export function usePatrol(island: IslandSummary, revision: number | undefined, kind?: PatrolKind) {
  const { island_id: islandId, map_revision: mapRevision } = island;
  const [draft, setDraft] = useState<Selection>();
  const [plan, setPlan] = useState<PatrolPreview>();
  const [prior, setPrior] = useState<Site[]>([]);
  const [saved, setSaved] = useState<StoredPatrol>(null);
  const [focused, focus] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const generation = useRef(0);
  const restored = useRef('');

  const preview = useCallback(async (selection: Selection, token?: string) => {
    const id = ++generation.current;
    setBusy(true);
    setError('');
    try {
      const result = await invoke<PatrolPreview>('preview_island_patrol', { selection, reviewed: token ?? null });
      if (id !== generation.current) return;
      setPlan(result);
      setPrior(result.sites);
      if (token) setSaved({ token, selection, status: null });
    } catch (err) {
      if (id !== generation.current) return;
      setError(String(err));
      setPlan(undefined);
    } finally {
      if (id === generation.current) setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (!kind || revision == null) return;
    const selection = defaults({ island_id: islandId, map_revision: mapRevision }, revision, kind);
    // Leaving the panel pauses polling without discarding unsaved exclusions.
    const key = JSON.stringify([islandId, mapRevision, revision, kind]);
    const restore = restored.current !== key;
    if (restore) {
      setPlan(undefined);
      setDraft(selection);
      setPrior([]);
      setSaved(null);
      focus(undefined);
      setError('');
    }
    setBusy(restore);
    let cancelled = false;
    let timer: number;
    async function read(first: boolean) {
      const id = generation.current;
      try {
        const data = await invoke<StoredPatrol>('read_island_patrol', { kind, islandId, mapRevision });
        if (cancelled || generation.current !== id) return;
        setSaved(data);
        if (first) {
          const savedSelection = data && 'selection' in data && data.selection.kind === kind ? data.selection : null;
          const current = savedSelection ? { ...savedSelection, overrides_revision: selection.overrides_revision } : selection;
          restored.current = key;
          setDraft(current);
          if (savedSelection) await preview(current);
          else setBusy(false);
        }
      } catch (err) {
        if (!cancelled && generation.current === id) {
          setError(String(err));
          if (first) setBusy(false);
        }
      } finally {
        if (!cancelled) timer = window.setTimeout(() => void read(false), 1500);
      }
    }
    void read(restore);
    return () => {
      cancelled = true;
      ++generation.current;
      window.clearTimeout(timer);
    };
  }, [kind, islandId, mapRevision, revision, preview]);

  const selection = draft?.kind === kind && draft?.overrides_revision === revision
    && draft?.island_id === islandId && draft.map_revision === mapRevision ? draft : undefined;
  const approved = reviewed(plan, saved, selection);
  const receipt = approved && saved && 'status' in saved ? saved.status : null;
  function edit(patch: Partial<Selection>) {
    if (!selection || busy) return;
    setDraft({ ...selection, ...patch });
    setPlan(undefined);
    setError('');
    if ('area' in patch || 'species' in patch) {
      setPrior([]);
      focus(undefined);
    }
  }
  const sites = selection ? visibleSites(plan, prior, selection) : [];
  return {
    selection, busy, error, edit, plan, approved, saved, receipt, focus, focused, sites,
    toggle: (site: Site) => {
      if (!selection) return;
      const next = toggleSite(selection, site);
      if (next !== selection) edit({ excluded: next.excluded });
    },
    rehearse: () => selection && preview(selection),
    save: () => plan && selection && preview(selection, plan.token),
    layer: { sites, focused, receipt, area: selection?.area ?? null, path: plan?.path },
  };
}
