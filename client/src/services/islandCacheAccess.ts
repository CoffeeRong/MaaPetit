import { invoke } from '@tauri-apps/api/core';
import { message } from '@tauri-apps/plugin-dialog';
import type { TFunction } from 'i18next';
import type { SelectedTask } from '@/types/interface';

export type CacheDecision = 'allowed' | 'denied';
export type CacheAccess = CacheDecision | 'ask';

export async function terrainAccess(decision?: CacheDecision): Promise<CacheAccess> {
  const { cacheAccess } = await invoke<{ cacheAccess: CacheAccess }>('island_scan_workspace', {
    request: { action: 'cacheAccess', decision },
  });
  if (!['ask', 'allowed', 'denied'].includes(cacheAccess) || (decision && decision !== cacheAccess))
    throw new Error('CacheAccessChanged');
  return cacheAccess;
}

type MapTask = Pick<SelectedTask, 'taskName' | 'optionValues'>;
function sourceOf(task: MapTask) {
  if (task.taskName === 'island_map_update') return 'pano';
  if (task.taskName !== 'island_map_init') return 'flat';
  const source = task.optionValues?.MapSource;
  return source?.type === 'select' ? source.caseName : 'pano';
}

export async function prepareTerrainAccess(tasks: MapTask[], t: TFunction) {
  const sources = tasks.map(sourceOf).filter(source => source !== 'flat' && source !== 'visual');
  if (!sources.length) return 'ready';
  let current = await terrainAccess();
  if (current === 'ask') {
    const yes = t('islandMap.cacheAllow');
    const no = t('islandMap.cacheDeny');
    const choice = await message(t('islandMap.cacheNotice'), {
      title: t('islandMap.cacheQuestion'),
      buttons: { yes, no, cancel: t('islandMap.cacheLater') },
    });
    if (choice === 'Yes' || choice === yes) current = await terrainAccess('allowed');
    else if (choice === 'No' || choice === no) current = await terrainAccess('denied');
    else return 'cancelled';
  }
  const needsCache = sources.some(source => source === 'game_cache' || source === 'flat_cache');
  return needsCache && current !== 'allowed' ? 'blocked' : 'ready';
}
