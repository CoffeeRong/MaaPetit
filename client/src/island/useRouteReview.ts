import { useEffect, useMemo, useReducer, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { makeItinerary, type Coordinate, type Itinerary, type RoutePreview, type RouteStatus } from './islandRoute';
import type { IslandSummary, MinimapSnapshot } from './minimapTypes';
import { playerFix } from './mapCoordinates';

type Review = { request: Itinerary; preview?: RoutePreview; error?: string };
type Selection = { goals: Coordinate[]; start?: Coordinate | null; passes?: number; returnToStart?: boolean };

async function preview(route: Itinerary) {
  const plan = await invoke<RoutePreview>('preview_island_route', { route });
  if (plan.goals.length !== route.goals.length || !!route.start !== !!plan.start) throw 'InvalidRoute';
  return plan;
}

async function reviewRoute(request: Itinerary, current: () => boolean): Promise<Review> {
  try {
    return { request, preview: await preview(request) };
  } catch (error) {
    if (!current() || !request.start || request.goals.length !== 1 ||
      !['UnsupportedStart', 'NoPath', 'goal_unreachable', 'ArrivalUnconfirmed'].includes(String(error))) throw error;
    // An unreachable or blocked origin must not prevent saving a valid landing.
    return { request, preview: await preview({ ...request, start: null }), error: String(error) };
  }
}

// The native planner has one slot. While it works, discard superseded edits
// before they reach the planner, including the extra landing-only lookup.
export function createRouteReviewer() {
  let queue = Promise.resolve();
  return (request: Itinerary, receive: (result: Review) => void) => {
    let current = true;
    queue = queue.then(async () => {
      if (!current) return;
      const result = await reviewRoute(request, () => current)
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
    return makeItinerary(island, revision, selection.goals, start, selection.passes, selection.returnToStart);
  }, [island?.island_id, island?.map_revision, island?.has_grid, revision, selection, origin, retry]);

  const submit = useMemo(createRouteReviewer, []);
  useEffect(() => {
    if (request) return submit(request, setReview);
  }, [request, submit]);

  const checked = review?.request === request ? review : undefined;
  return { player, plan: checked?.preview, error: checked?.error,
    pending: !!request && !checked, refresh, needsLocation: !start };
}
