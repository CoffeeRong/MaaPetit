import { FIX_TTL_MS, type Coordinate, type RouteStatus } from './islandRoute';
import type { IslandSummary, MinimapSnapshot, RectTuple } from './minimapTypes';

const SNAPSHOT_TTL_MS = 5_000;
type Fix = { point: Coordinate; expires: number };

export function liveSnapshot(island: IslandSummary, snap: MinimapSnapshot | null, now: number) {
  if (!snap?.active || snap.island_id !== island.island_id || snap.map_revision !== island.map_revision
      || !island.map_revision || snap.pano_w !== island.pano_w || snap.pano_h !== island.pano_h
      || !Number.isFinite(snap.updated_at_ms) || Math.abs(now - snap.updated_at_ms) >= SNAPSHOT_TTL_MS) return null;
  return snap;
}

export function cellLabel(point: Coordinate, map: IslandSummary) {
  if (map.map_source === 'visual') return `${Math.round(point.x)}, ${Math.round(point.y)} px`;
  return [point.x, point.y].map((v) => Math.floor(v / map.tile_px)).join(', ');
}

export function contains(map: IslandSummary, point: Coordinate, bounds?: RectTuple) {
  const [x, y, width, height] = bounds ?? [0, 0, map.pano_w, map.pano_h];
  return Number.isFinite(point?.x) && Number.isFinite(point?.y)
    && point.x >= x && point.y >= y && point.x < x + width && point.y < y + height;
}

export function playerFix(island: IslandSummary, revision: number, snapshot: MinimapSnapshot | null,
  status: RouteStatus | undefined, now: number): Fix | null {
  const live = liveSnapshot(island, snapshot, now);
  if (live?.pose && live.gps?.mode !== 'rehearse' && live.pose.confidence >= 0.5
    && contains(island, live.pose)) {
    return { point: live.pose, expires: live.updated_at_ms + SNAPSHOT_TTL_MS };
  }
  if (status?.state === 'located' && status.island_id === island.island_id
    && status.map_revision === island.map_revision && status.overrides_revision === revision
    && status.player && contains(island, status.player) && status.observed_at_ms
    && Math.abs(now - status.observed_at_ms) < FIX_TTL_MS) {
    return { point: status.player, expires: status.observed_at_ms + FIX_TTL_MS };
  }
  return null;
}
