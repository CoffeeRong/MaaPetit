import { invoke } from '@tauri-apps/api/core';
import { emitTo, listen } from '@tauri-apps/api/event';
import { useEffect, useState } from 'react';
import type { IslandSummary, MinimapWaypoint } from './minimapTypes';

export interface Coordinate { x: number; y: number }

export interface RouteOptions {
  passes?: number;
  returnToStart?: boolean;
  preferStairs?: boolean;
}

export interface Itinerary {
  island_id: string;
  map_revision: string;
  overrides_revision: number;
  goals: Coordinate[];
  start: Coordinate | null;
  search_hint?: Coordinate;
  passes: number;
  return_to_start: boolean;
  prefer_stairs: boolean;
}

export interface RoutePreview {
  start?: Coordinate;
  startWarning?: 'UnsafeEndpoint';
  goals: Coordinate[];
  path?: MinimapWaypoint[];
  seconds?: number;
  checks?: number;
  checkSeconds?: number;
  meters?: number;
  jumps?: number;
  count?: number;
}

export type RouteStatus = {
  session_id: string;
  island_id: string;
  map_revision: string;
  seq: number;
  done: number;
  skipped: number;
  remaining: number;
  pending_goals?: Coordinate[];
  prefer_stairs?: boolean;
  state: 'idle' | 'preparing' | 'accepted' | 'locating' | 'running' | 'replanning' | 'stopping'
    | 'located' | 'stopped' | 'arrived' | 'busy' | 'failed';
  reason?: string;
  legacy?: boolean;
  locate_only?: boolean;
  overrides_revision?: number;
  observed_at_ms?: number;
  player?: Coordinate | null;
};

export type RouteCommand =
  | { action: 'locate'; route: Itinerary }
  | { action: 'start'; route: Itinerary; legacy?: boolean }
  | { action: 'replace'; session: string; cursor: number; route: Itinerary }
  | { action: 'stop' | 'skip'; session: string; cursor: number }
  | { action: 'subscribe' };

export const FIX_TTL_MS = 30_000;

export const ROUTE_EVENT = 'minimap:route-command';
export const STATUS_EVENT = 'minimap:route-status';

function sendRoute(command: RouteCommand) {
  return emitTo('main', ROUTE_EVENT, command);
}

function isNavigating(status?: RouteStatus) {
  return !!status && ['preparing', 'accepted', 'locating', 'running', 'replanning', 'stopping'].includes(status.state);
}

function useRouteStatus(enabled: boolean) {
  const [status, setStatus] = useState<RouteStatus>();
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const registration = listen<RouteStatus>(STATUS_EVENT, ({ payload }) => {
      if (alive) setStatus(payload);
    });
    void registration.then(() => { if (alive) void sendRoute({ action: 'subscribe' }); });
    return () => { alive = false; void registration.then((off) => off()); };
  }, [enabled]);
  return status;
}

export function makeItinerary(island: IslandSummary, revision: number, goals: Coordinate[],
  start: Coordinate | null = null, options: RouteOptions = {}): Itinerary {
  return {
    island_id: island.island_id, map_revision: island.map_revision, overrides_revision: revision,
    goals: goals.map(({ x, y }) => ({ x, y })), start: start && { x: start.x, y: start.y },
    passes: options.passes ?? 1, return_to_start: options.returnToStart ?? false,
    prefer_stairs: options.preferStairs ?? true,
  };
}

/** Both windows must launch the reviewed landings and let the agent locate
 * the real starting point. A simulated start never reaches the controller. */
export function useIslandRoute(island: IslandSummary | null, revision: number) {
  const visual = island?.map_source === 'visual';
  const status = useRouteStatus(!visual);
  const active = isNavigating(status);
  const sameMap = !!island && status?.island_id === island.island_id && status.map_revision === island.map_revision;
  const changing = sameMap && status?.state === 'running' && !status.legacy;

  async function locate(goals: Coordinate[], hint?: Coordinate) {
    if (!island?.has_scan || !island.has_grid || visual) throw 'ScanRequired';
    if (active) throw 'busy';
    const route = makeItinerary(island, revision, goals);
    if (hint) route.search_hint = { x: hint.x, y: hint.y };
    await sendRoute({ action: 'locate', route });
  }

  async function launch(goals: Coordinate[], options: RouteOptions = {}, legacy = false, hint?: Coordinate) {
    if (!island?.has_scan || !island.has_grid || visual) throw 'ScanRequired';
    if (active && (!changing || legacy)) throw 'busy';
    const route = makeItinerary(island, revision, goals, null, options);
    if (hint && !legacy && !changing) route.search_hint = { x: hint.x, y: hint.y };
    if (changing && status) await sendRoute({ action: 'replace', session: status.session_id, cursor: status.done + status.skipped, route });
    else await sendRoute({ action: 'start', route, legacy });
  }

  async function control(action: 'skip' | 'stop') {
    if (!active || !status || (action === 'skip' && !changing)) return;
    await sendRoute({ action, session: status.session_id, cursor: status.done + status.skipped });
  }

  async function markTarget(goal: Coordinate, preferStairs: boolean) {
    if (!island?.has_scan || !island.has_grid || visual || active) throw 'busy';
    await invoke('save_minimap_target', { route: makeItinerary(island, revision, [goal], null, { preferStairs }) });
  }

  return { status, active, sameMap, changing, locate, launch, control, markTarget };
}

export function pointShifted(a: Coordinate, b: Coordinate, tile: number) {
  return Math.floor(a.x / tile) !== Math.floor(b.x / tile) || Math.floor(a.y / tile) !== Math.floor(b.y / tile);
}
