import type { IslandSummary, RectTuple } from '@/island/minimapTypes';
import type { Point } from './geometry';

export type PatrolKind = 'logging';
export interface Selection {
  kind: PatrolKind;
  island_id: string;
  map_revision: string;
  overrides_revision: number;
  area: RectTuple | null;
  species: 'plain' | 'fruit' | 'all';
  limit: number;
  auto_eat: boolean;
  excluded: string[];
}
export type Site = Point & {
  id: string;
  category: string;
  stand: Point | null;
  heading: number;
  order?: number;
  locked: boolean;
  state: 'pending' | 'unreachable' | 'excluded' | 'deferred';
};
export interface PatrolPreview {
  token: string;
  sites: Site[];
  path: Point[];
  start: Point;
  meters: number;
}
interface Visit {
  state: 'done' | 'skipped' | 'unreachable' | 'failed';
  reason: string;
  swings: number;
  picked: boolean;
  elapsedMs: number;
}
export interface Receipt {
  state: 'running' | 'working' | 'completed' | 'failed' | 'stopped' | 'locating';
  reason: string;
  current: string | null;
  done: number;
  records: Record<string, Visit>;
  elapsedMs: number;
}
export type StoredPatrol = null | { other: true } | { selection: Selection; token: string; status: Receipt | null };
export interface PatrolLayer {
  sites: Site[];
  area: RectTuple | null;
  path?: Point[];
  receipt?: Receipt | null;
  focused?: string;
}

export function defaults(map: Pick<IslandSummary, 'island_id' | 'map_revision'>, revision: number, kind: PatrolKind): Selection {
  return { kind, island_id: map.island_id, map_revision: map.map_revision, overrides_revision: revision,
    area: null, species: 'plain', limit: 0, auto_eat: false, excluded: [] };
}

export function toggleSite(selection: Selection, { id, locked }: Site) {
  if (locked) return selection;
  const items = new Set(selection.excluded);
  if (items.has(id)) items.delete(id);
  else items.add(id);
  return { ...selection, excluded: [...items].sort() };
}

export function reviewed(plan: PatrolPreview | undefined, saved: StoredPatrol, selection: Selection | undefined) {
  if (!plan || !selection || !saved || !('token' in saved) || saved.token !== plan.token) return false;
  const original = saved.selection;
  return original.island_id === selection.island_id && original.map_revision === selection.map_revision
    && original.overrides_revision === selection.overrides_revision && original.kind === selection.kind
    && original.species === selection.species && original.limit === selection.limit
    && original.auto_eat === selection.auto_eat && JSON.stringify(original.area) === JSON.stringify(selection.area)
    && original.excluded.length === selection.excluded.length
    && original.excluded.every((id, index) => id === selection.excluded[index]);
}

export function visibleSites(plan: PatrolPreview | undefined, prior: Site[], selection: Selection): Site[] {
  if (plan) return plan.sites;
  // Keep candidate locations while toggling several exclusions. A previous order
  // or path must never look like an approved route after editing.
  const excluded = new Set(selection.excluded);
  return prior.map(site => ({ ...site, order: undefined,
    state: site.locked || excluded.has(site.id) ? 'excluded' : site.state === 'unreachable' ? 'unreachable' : 'deferred' }));
}

export function nearestSite(sites: Site[], point: Point, radius: number) {
  let found: Site | undefined;
  for (const site of sites) {
    const distance = Math.hypot(site.x - point.x, site.y - point.y);
    if (distance < radius) {
      radius = distance;
      found = site;
    }
  }
  return found?.id;
}

export function siteState(site: Site, receipt?: Receipt | null) {
  if (receipt?.current === site.id) return 'current';
  return receipt?.records[site.id]?.state ?? site.state;
}

export const siteColor = {
  pending: '#2563eb', excluded: '#64748b', unreachable: '#dc2626', deferred: '#94a3b8',
  current: '#c026d3', done: '#008761', skipped: '#b45309', failed: '#b91c1c',
};
