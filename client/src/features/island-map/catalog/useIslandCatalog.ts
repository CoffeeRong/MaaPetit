import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import type { IslandSummary } from '@/island/minimapTypes';

interface PreviewData {
  revision: string;
  modified_ms: number;
  image: string | null;
}

function getScanPreview(revision: string | null) {
  return invoke<PreviewData | null>('get_scan_preview', { revision });
}

export interface ScanPreview {
  revision: string;
  modified: number;
  load: () => Promise<string | null>;
}

async function latestScan(): Promise<ScanPreview | null> {
  const scan = await getScanPreview(null);
  if (!scan) return null;
  const { revision, modified_ms } = scan;
  return {
    revision,
    modified: modified_ms,
    load: async () => {
      const current = await getScanPreview(revision);
      return current?.revision === revision ? current.image : null;
    },
  };
}

export function useIslandCatalog() {
  const [islands, setIslands] = useState<IslandSummary[]>();
  const [preview, setPreview] = useState<ScanPreview | null>(null);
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
        const [list, scan] = await Promise.all([
          invoke<IslandSummary[]>('list_cached_islands'),
          latestScan().catch(() => null),
        ]);
        if (alive) {
          setPreview((prev) => prev?.revision === scan?.revision ? prev : scan);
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
  return { islands, island, preview, select, refresh, error, generation, changed };
}
