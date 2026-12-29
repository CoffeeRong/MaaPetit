import { useEffect, useMemo, useReducer, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { makeItinerary, type Coordinate, type Itinerary, type RouteOptions, type RoutePreview, type RouteStatus } from './islandRoute';
import type { IslandSummary, MinimapSnapshot } from './minimapTypes';
import { playerFix } from './mapCoordinates';

type Review = { request: Itinerary; preview?: RoutePreview; error?: string };
type Selection = RouteOptions & { goals: Coordinate[]; start?: Coordinate | null };

async function reviewRoute(request: Itinerary): Promise<Review> {
  const response = await invoke<RoutePreview & { routeError?: string }>('preview_island_route', { route: request });
  const { routeError, ...preview } = response;
  if (preview.goals.length !== request.goals.length) throw 'InvalidRoute';
  if (routeError !== undefined) {
    if (!request.start || request.goals.length !== 1 || Object.keys(preview).some(key => key !== 'goals') ||
      !['UnsupportedStart', 'NoPath', 'goal_unreachable', 'ArrivalUnconfirmed'].includes(routeError)) throw 'InvalidRoute';
    return { request, preview: { goals: preview.goals }, error: routeError };
  }
  if (!!request.start !== !!preview.start) throw 'InvalidRoute';
  return { request, preview };
}

// Only the newest pending draft enters the native planner's single slot.
export function createRouteReviewer() {
  let queue = Promise.resolve();
  return (request: Itinerary, receive: (result: Review) => void) => {
    let current = true;
    queue = queue.then(async () => {
      if (!current) return;
      const result = await reviewRoute(request)
        .catch((err) => ({ request, error: String(err) }));
      if (current) receive(result);
    });
    return () => { current = false; };
  };
}

/** A click only runs the offline planner. Opening the game map needs a separate explicit command. */
export function useRouteReview(island: IslandSummary | null, revision: number, snapshot: MinimapSnapshot | null,
  status: RouteStatus | undefined, selection: Selection | null) {
  const [review, setReview] = useState<Review>();
  const [retry, refresh] = useReducer((value: number) => value + 1, 0);
  const [, expire] = useReducer((value: number) => value + 1, 0);
  const fix = island && playerFix(island, revision, snapshot, status, Date.now());
  const expires = fix?.expires;
  useEffect(() => {
    if (expires == null) return;
    const timer = setTimeout(expire, Math.max(1, expires - Date.now() + 1));
    return () => clearTimeout(timer);
  }, [expires]);

  const player = fix?.point ?? null;
  const start = selection?.start ?? player;
  const tile = island?.tile_px || 1;
  // Navigation can move several cells while the draft is being edited.
  // Freeze its preview per edit. Replacements are replanned from the live fix.
  const moving = status?.state === 'running' && status.island_id === island?.island_id;
  const origin = start && (moving && !selection?.start ? 'moving'
    : Math.floor(start.x / tile) + ',' + Math.floor(start.y / tile));
  const request = useMemo(() => {
    if (!island?.has_grid || !selection?.goals.length) return null;
    return makeItinerary(island, revision, selection.goals, start, selection);
  }, [island?.island_id, island?.map_revision, island?.has_grid, revision, selection, origin, retry]);

  const submit = useMemo(createRouteReviewer, []);
  useEffect(() => {
    if (request) return submit(request, setReview);
  }, [request, submit]);

  const checked = review?.request === request ? review : undefined;
  return { player, plan: checked?.preview, error: checked?.error,
    pending: !!request && !checked, refresh, needsLocation: !start };
}
