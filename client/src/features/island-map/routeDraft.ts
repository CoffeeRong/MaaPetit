import type { IslandSummary } from '@/island/minimapTypes';
import { contains } from '@/island/mapCoordinates';
import type { Point } from './geometry';

export type Draft = {
  goals: Point[];
  start: Point | null;
  passes: number;
  returnToStart: boolean;
  preferStairs: boolean;
};

export type SavedRoute = {
  format: 'maapetit-route-v1';
  name: string;
  island: string;
  revision: string;
  width: number;
  height: number;
  tile: number;
  draft: Draft;
};

export const MAX_POINTS = 64;
export const MAX_FAVORITES = 60;
export const emptyDraft = (): Draft => ({ goals: [], start: null, passes: 1, returnToStart: false, preferStairs: true });

export function moveGoal(goals: Point[], index: number, delta: number) {
  const moved = [...goals];
  const next = index + delta;
  if (index < 0 || index >= goals.length || next < 0 || next >= goals.length) return goals;
  moved.splice(next, 0, ...moved.splice(index, 1));
  return moved;
}

const distance = (a: Point, b: Point) => Math.hypot(b.x - a.x, b.y - a.y);

export function estimatedLength(draft: Draft) {
  const { goals, start, returnToStart, passes } = draft;
  if (!goals.length) return 0;
  let leg = 0;
  for (let i = 1; i < goals.length; i++) leg += distance(goals[i - 1], goals[i]);
  const first = goals[0], last = goals[goals.length - 1];
  const origin = start ?? first;
  if (returnToStart) return (leg + distance(origin, first) + distance(last, origin)) * passes;
  return distance(origin, first) + leg * passes + distance(last, first) * (passes - 1);
}

/** Geometric 2-opt. Keep the first stop fixed without a known start. The planner checks actual terrain. */
export function optimizeOrder(draft: Draft): Draft {
  let best = draft;
  let length = estimatedLength(best);
  for (let pass = 0; pass < 8; pass++) {
    let changed = false;
    for (let i = draft.start ? 0 : 1; i < best.goals.length - 1; i++) {
      for (let j = i + 1; j < best.goals.length; j++) {
        const goals = [...best.goals];
        goals.splice(i, j - i + 1, ...goals.slice(i, j + 1).reverse());
        const candidate = { ...draft, goals };
        const nextLength = estimatedLength(candidate);
        if (nextLength + 0.01 < length) {
          best = candidate;
          length = nextLength;
          changed = true;
        }
      }
    }
    if (!changed) break;
  }
  return best;
}

export function saveDraft(island: IslandSummary, name: string, draft: Draft): SavedRoute {
  return {
    format: 'maapetit-route-v1', name: name.trim().slice(0, 64), island: island.island_id,
    revision: island.map_revision, width: island.pano_w, height: island.pano_h,
    tile: island.tile_px, draft,
  };
}

/** Only coordinates and itinerary options cross the import boundary. Never import an execution request. */
export function readDraft(island: IslandSummary, raw: unknown): SavedRoute {
  const saved = raw as Partial<SavedRoute> | null;
  if (saved?.format !== 'maapetit-route-v1' || typeof saved.name !== 'string' || !saved.name.trim()
      || saved.name.length > 64 || !saved.draft || typeof saved.revision !== 'string' || !saved.revision) {
    throw new Error('InvalidRoute');
  }
  if (saved.island !== island.island_id || saved.width !== island.pano_w || saved.height !== island.pano_h
      || saved.tile !== island.tile_px) throw new Error('WrongIsland');
  const { start, goals, passes, returnToStart, preferStairs = true } = saved.draft;
  if (!Array.isArray(goals) || !goals.length || goals.length > MAX_POINTS || typeof returnToStart !== 'boolean'
      || typeof preferStairs !== 'boolean'
      || !Number.isInteger(passes) || passes < 1 || passes > 20 || goals.length * passes > 256) {
    throw new Error('InvalidRoute');
  }
  const point = (p: Point) => {
    if (!contains(island, p)) throw new Error('InvalidPoint');
    return { x: p.x, y: p.y };
  };
  const clean = saveDraft(island, saved.name, { start: start === null ? null : point(start),
    goals: goals.map(point), passes, returnToStart, preferStairs });
  return { ...clean, revision: saved.revision };
}

export const favoritesKey = (id: string) => 'maapetit.island.routes.v1.' + id;

export async function exportRoute(route: SavedRoute) {
  const { save } = await import('@tauri-apps/plugin-dialog');
  const path = await save({ defaultPath: 'MaaPetit-route.json', filters: [{ name: 'MaaPetit', extensions: ['json'] }] });
  if (path) {
    const { writeTextFile } = await import('@tauri-apps/plugin-fs');
    await writeTextFile(path, JSON.stringify(route, null, 2));
  }
}

export async function importRoute(island: IslandSummary) {
  const { open } = await import('@tauri-apps/plugin-dialog');
  const path = await open({ multiple: false, directory: false, filters: [{ name: 'MaaPetit', extensions: ['json'] }] });
  if (!path) return;
  const { stat, readTextFile } = await import('@tauri-apps/plugin-fs');
  if ((await stat(path)).size > 64 * 1024) throw new Error('InvalidRoute');
  const text = await readTextFile(path);
  return readDraft(island, JSON.parse(text.replace(/^\uFEFF/, '')));
}
