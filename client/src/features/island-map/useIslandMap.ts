import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { useIslandAtlas } from '@/island/useIslandAtlas';
import type { IslandSummary, MinimapSnapshot } from '@/island/minimapTypes';
import { liveSnapshot } from '@/island/mapCoordinates';

export function useIslandCatalog() {
  const [islands, setIslands] = useState<IslandSummary[]>();
  const [selected, select] = useState('');
  const previous = useRef<IslandSummary | undefined>(undefined);
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState('');
  const [generation, setGeneration] = useState(0);
  const refresh = useCallback(() => setGeneration((n) => n + 1), []);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const update = async () => {
      try {
        const list = await invoke<IslandSummary[]>('list_cached_islands');
        if (alive) {
          select((id) => list.some((item) => item.island_id === id) ? id : list[0]?.island_id ?? '');
          setIslands((last) => JSON.stringify(last) === JSON.stringify(list) ? last : list);
          setError('');
        }
      } catch (err) {
        if (alive) setError(String(err));
      } finally {
        if (alive) timer = setTimeout(update, 5000);
      }
    };
    void update();
    return () => { alive = false; clearTimeout(timer); };
  }, [generation]);
  const island = islands?.find((item) => item.island_id === selected) ?? islands?.[0];
  useEffect(() => {
    const prior = previous.current;
    previous.current = island;
    if (island && prior && prior.island_id === island.island_id && prior.map_revision !== island.map_revision) {
      setChanged(true);
    } else if (prior?.island_id !== island?.island_id) setChanged(false);
  }, [island]);
  return { islands, island, select, refresh, error, generation, changed };
}

export function useIslandLayers(island: IslandSummary, generation: number) {
  const [snapshot, setSnapshot] = useState<MinimapSnapshot | null>(null);
  const layers = useIslandAtlas(island, snapshot, true, generation);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      const data = await invoke<MinimapSnapshot | null>('get_minimap_snapshot').catch(() => null);
      if (!alive) return;
      const live = liveSnapshot(island, data, Date.now());
      setSnapshot((last) => last?.updated_at_ms === live?.updated_at_ms ? last : live);
      timer = setTimeout(read, live ? 180 : 1200);
    };
    void read();
    return () => { alive = false; clearTimeout(timer); };
  }, [island]);
  return { ...layers, snapshot };
}
