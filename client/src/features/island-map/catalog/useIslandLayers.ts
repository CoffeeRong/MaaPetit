import { useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { useIslandAtlas } from '@/island/useIslandAtlas';
import type { IslandSummary, MinimapSnapshot } from '@/island/minimapTypes';
import { liveSnapshot } from '@/island/mapCoordinates';

export function useIslandLayers(island: IslandSummary, generation: number) {
  const [snapshot, setSnapshot] = useState<MinimapSnapshot | null>(null);
  const layers = useIslandAtlas(island, snapshot, true, generation);
  useEffect(() => {
    if (island.map_source === 'visual') return;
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
