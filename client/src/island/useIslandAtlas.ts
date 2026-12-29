import { useCallback, useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import {
  EMPTY_OVERRIDES, type IslandSummary, type MinimapOverrides, type MinimapOverridesPatch,
  type MinimapSnapshot, type MinimapTreeItem,
} from './minimapTypes';

interface AnnotationEvent {
  island_id: string;
  map_revision: string;
  overrides: MinimapOverrides;
}

interface Atlas {
  key: string;
  imagesLoaded: boolean;
  scan: HTMLImageElement | null;
  cache: HTMLImageElement | null;
  trees: MinimapTreeItem[];
  overrides: MinimapOverrides;
}

type Layer = 'scan' | 'cache';

async function readLayer(islandId: string, mapRevision: string, layer: Layer, fullSize: boolean): Promise<HTMLImageElement | null> {
  try {
    const image = new Image();
    image.src = await invoke<string>('get_island_image', { islandId, mapRevision, layer, fullSize });
    await image.decode();
    return image;
  } catch {
    return fullSize ? readLayer(islandId, mapRevision, layer, false) : null;
  }
}

function mapTrees(objects: { trees?: Record<string, unknown>[] }): MinimapTreeItem[] {
  return (objects?.trees ?? []).filter((tree) => !tree.removed).map((tree) => ({
    id: String(tree.id ?? ''),
    x: Number(tree.x),
    y: Number(tree.y),
    approach_x: Number(tree.approach_x ?? tree.x),
    approach_y: Number(tree.approach_y ?? tree.y),
    species: tree.species === 'fruit' ? 'fruit' as const : 'plain' as const,
    has_fruit_now: Boolean(tree.has_fruit_now),
    state: 'pending',
  })).filter(({ x, y }) => Number.isFinite(x) && Number.isFinite(y));
}

async function readAnnotations(islandId: string, mapRevision: string) {
  const data = await invoke<{ trees?: Record<string, unknown>[]; overrides: MinimapOverrides }>(
    'get_island_annotations', { islandId, mapRevision },
  );
  return { trees: mapTrees(data), overrides: { ...EMPTY_OVERRIDES, ...data?.overrides } };
}

// A webview only holds decoded images for its current map. Annotation changes
// can therefore refresh independently, even while a full PNG is decoding.
export function useIslandAtlas(
  island: IslandSummary | null, snapshot: MinimapSnapshot | null, fullSize: boolean, generation = 0,
) {
  const [data, setData] = useState<Atlas>();
  const [error, setError] = useState('');
  const islandId = island?.island_id;
  const mapRevision = island?.map_revision;
  const key = JSON.stringify([islandId, mapRevision, generation]);
  const atlas = data?.key === key ? data : undefined;
  const live = snapshot?.island_id === islandId ? snapshot : null;
  const terrain = island?.has_preview || !!live?.gps?.base_layer_available?.includes('cache');
  const scan = island?.has_scan;
  const edits = live?.overrides_revision;

  const accept = useCallback((overrides: MinimapOverrides) => {
    setData((prev) => prev?.key === key && overrides.revision > prev.overrides.revision
      ? { ...prev, overrides } : prev);
  }, [key]);

  useEffect(() => {
    if (!islandId || !mapRevision) return;
    let alive = true;
    setError('');
    let newest: MinimapOverrides | undefined;
    const off = listen<AnnotationEvent>('minimap:overrides-updated', ({ payload }) => {
      if (alive && payload.island_id === islandId && payload.map_revision === mapRevision) {
        if (!newest || newest.revision < payload.overrides.revision) newest = payload.overrides;
        accept(payload.overrides);
      }
    });
    void readAnnotations(islandId, mapRevision).then(({ trees, overrides }) => {
      if (!alive) return;
      const latest = newest && newest.revision > overrides.revision ? newest : overrides;
      setData((prev) => {
        if (prev?.key !== key) return { key, imagesLoaded: false, scan: null, cache: null, trees, overrides: latest };
        return { ...prev, trees, overrides: prev.overrides.revision > latest.revision ? prev.overrides : latest };
      });
    }).catch((err) => { if (alive) setError(String(err)); });
    return () => { alive = false; void off.then((unlisten) => unlisten()); };
  }, [islandId, mapRevision, edits, key, accept]);

  const loaded = !!atlas;
  useEffect(() => {
    if (!loaded || !islandId || !mapRevision) return;
    let alive = true;
    const load = async (layer: Layer) => {
      const image = await readLayer(islandId, mapRevision, layer, layer === 'scan' && fullSize);
      if (alive && image) setData((prev) => prev?.key === key ? { ...prev, [layer]: image } : prev);
    };
    void Promise.all([scan && load('scan'), terrain && load('cache')]).then(() => {
      if (alive) setData((prev) => prev?.key === key ? { ...prev, imagesLoaded: true } : prev);
    });
    return () => { alive = false; };
  }, [loaded, islandId, mapRevision, fullSize, key, scan, terrain]);

  const saveEdits = async (patch: MinimapOverridesPatch) => {
    if (!atlas || !islandId || !mapRevision) throw new Error('MapChanged');
    const overrides = await invoke<MinimapOverrides>('save_minimap_overrides', {
      islandId, patch: { ...patch, map_revision: mapRevision, expected_revision: atlas.overrides.revision },
    });
    accept(overrides);
  };
  return { atlas, error, saveEdits };
}

export type { Atlas };
