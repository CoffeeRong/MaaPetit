import { invoke } from '@tauri-apps/api/core';
import { emitTo, listen } from '@tauri-apps/api/event';
import { useEffect, useState } from 'react';
import type { IslandSummary, MinimapWaypoint } from './minimapTypes';

export interface Coordinate { x: number; y: number }

export interface Itinerary {
  island_id: string;
  map_revision: string;
  overrides_revision: number;
  goals: Coordinate[];
  start: Coordinate | null;
  passes: number;
  return_to_start: boolean;
}

export interface RoutePreview {
  start?: Coordinate;
  goals: Coordinate[];
  path?: MinimapWaypoint[];
  seconds?: number;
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
  state: 'idle' | 'preparing' | 'accepted' | 'locating' | 'running' | 'replanning' | 'stopping'
    | 'stopped' | 'arrived' | 'busy' | 'failed';
  reason?: string;
  legacy?: boolean;
};

export type RouteCommand =
  | { action: 'start'; route: Itinerary; legacy?: boolean }
  | { action: 'replace'; session: string; route: Itinerary }
  | { action: 'stop' | 'skip'; session: string }
  | { action: 'subscribe' };

export const ROUTE_EVENT = 'minimap:route-command';
export const STATUS_EVENT = 'minimap:route-status';

export function sendRoute(command: RouteCommand) {
  return emitTo('main', ROUTE_EVENT, command);
}

export function isNavigating(status?: RouteStatus) {
  return !!status && ['preparing', 'accepted', 'locating', 'running', 'replanning', 'stopping'].includes(status.state);
}

export function useRouteStatus() {
  const [status, setStatus] = useState<RouteStatus>();
  useEffect(() => {
    let alive = true;
    const registration = listen<RouteStatus>(STATUS_EVENT, ({ payload }) => {
      if (alive) setStatus(payload);
    });
    void registration.then(() => { if (alive) void sendRoute({ action: 'subscribe' }); });
    return () => { alive = false; void registration.then((off) => off()); };
  }, []);
  return status;
}

export function makeItinerary(island: IslandSummary, revision: number, goals: Coordinate[],
  start: Coordinate | null = null, passes = 1, returnToStart = false): Itinerary {
  return {
    island_id: island.island_id, map_revision: island.map_revision, overrides_revision: revision,
    goals: goals.map(({ x, y }) => ({ x, y })), start: start && { x: start.x, y: start.y },
    passes, return_to_start: returnToStart,
  };
}

export function previewRoute(route: Itinerary) {
  return invoke<RoutePreview>('preview_island_route', { route });
}

export function pointShifted(a: Coordinate, b: Coordinate, tile: number) {
  return Math.floor(a.x / tile) !== Math.floor(b.x / tile) || Math.floor(a.y / tile) !== Math.floor(b.y / tile);
}
