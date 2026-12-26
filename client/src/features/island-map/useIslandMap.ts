import { useCallback, useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { mapTrees } from '@/windows/minimapObjects';
import { EMPTY_OVERRIDES, type IslandSummary, type MinimapOverrides, type MinimapOverridesPatch, type MinimapSnapshot } from '@/windows/minimapTypes';
import { liveSnapshot } from './geometry';

async function layer(command: string, islandId: string, fullSize = false): Promise<HTMLImageElement | null> {
  try {
    const image = new Image();
    image.src = await invoke<string>(command, { islandId, fullSize });
    await image.decode();
    return image;
  } catch {
    return fullSize ? layer(command, islandId, false) : null;
  }
}

async function loadIsland(island: IslandSummary) {
  const islandId = island.island_id;
  const [scan, cache, objects, overrides] = await Promise.all([
    layer('get_minimap_pano_data_url', islandId, true),
    layer('get_minimap_cache_layer_data_url', islandId),
    invoke<{ trees?: Record<string, unknown>[] }>('get_minimap_island_objects', { islandId }),
    invoke<MinimapOverrides>('get_minimap_overrides', { islandId }),
  ]);
  return { scan, cache, trees: mapTrees(objects), overrides: { ...EMPTY_OVERRIDES, ...overrides } };
}

export type Atlas = Awaited<ReturnType<typeof loadIsland>>;

export function useIslandCatalog() {
  const [islands, setIslands] = useState<IslandSummary[]>();
  const [selected, select] = useState('');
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
  return { islands, island, select, refresh, error, generation };
}

export function useIslandLayers(island: IslandSummary, generation: number) {
  const [atlas, setAtlas] = useState<Atlas>();
  const [error, setError] = useState('');
  const [snapshot, setSnapshot] = useState<MinimapSnapshot | null>(null);
  useEffect(() => {
    let alive = true;
    setError('');
    void loadIsland(island).then((data) => {
      if (alive) setAtlas(data);
    }).catch((err) => { if (alive) setError(String(err)); });
    const off = listen<{ island_id: string; overrides: MinimapOverrides }>('minimap:overrides-updated', ({ payload }) => {
      if (alive && payload.island_id === island.island_id) {
        setAtlas((prev) => prev && { ...prev, overrides: payload.overrides });
      }
    });
    return () => { alive = false; void off.then((unlisten) => unlisten()); };
  }, [island, generation]);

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
  const saveEdits = async (patch: MinimapOverridesPatch) => {
    if (!atlas) return;
    const overrides = await invoke<MinimapOverrides>('save_minimap_overrides', {
      islandId: island.island_id,
      patch: { ...patch, map_revision: island.map_revision, expected_revision: atlas.overrides.revision },
    });
    setAtlas((current) => current && { ...current, overrides });
  };
  return { atlas, error, snapshot, saveEdits };
}
