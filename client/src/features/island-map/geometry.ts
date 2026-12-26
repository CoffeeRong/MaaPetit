import type { IslandSummary, MinimapSnapshot, RectTuple, ViewportTransform } from '@/island/minimapTypes';
import { screenToWorld } from '@/island/minimapCanvas';

export type Point = { x: number; y: number };
export type MapLayer = 'scan' | 'cache' | 'blend';
export type MapTool = 'point' | 'origin' | 'marker' | 'block' | 'area';
export type MapState = 'updating' | 'missing' | 'terrain' | 'scan' | 'aligned' | 'located';
export type Frame = { width: number; height: number };
export type Camera = Point & { zoom: number };

export function mapState(island: IslandSummary, snap: MinimapSnapshot | null): MapState {
  if (!island.map_revision) return 'updating';
  if (!island.has_grid || !island.pano_w || !island.pano_h) return 'missing';
  if (!island.has_scan) return 'terrain';
  if (snap?.pose && snap.gps?.mode !== 'rehearse' && snap.pose.confidence > 0) return 'located';
  return island.has_terrain ? 'aligned' : 'scan';
}

export function liveSnapshot(island: IslandSummary, snap: MinimapSnapshot | null, now: number) {
  if (!snap?.active || snap.island_id !== island.island_id || snap.map_revision !== island.map_revision
      || !island.map_revision || snap.pano_w !== island.pano_w || snap.pano_h !== island.pano_h
      || !Number.isFinite(snap.updated_at_ms) || Math.abs(now - snap.updated_at_ms) > 5000) return null;
  return snap;
}

export function contains(map: IslandSummary, point: Point, bounds?: RectTuple) {
  const [x, y, width, height] = bounds ?? [0, 0, map.pano_w, map.pano_h];
  return Number.isFinite(point?.x) && Number.isFinite(point?.y)
    && point.x >= x && point.y >= y && point.x < x + width && point.y < y + height;
}

export function rectangle(a: Point, b: Point): RectTuple {
  return [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(a.x - b.x), Math.abs(a.y - b.y)];
}

export function viewport(frame: Frame, map: IslandSummary, camera: Camera, bounds?: RectTuple): ViewportTransform {
  const { pano_w: worldW, pano_h: worldH } = map;
  const [x, y, width, height] = bounds ?? [0, 0, worldW, worldH];
  const fit = Math.min(Math.max(1, frame.width - 24) / width, Math.max(1, frame.height - 24) / height);
  const scale = fit * camera.zoom;
  // Fit the visible region while keeping world coordinates in the original image.
  const offset = (extent: number, start: number, length: number, center: number) => {
    const size = scale * length;
    const origin = -start * scale;
    if (size <= extent) return origin + (extent - size) / 2;
    return Math.min(origin, Math.max(origin + extent - size, extent / 2 - center * scale));
  };
  return { scale, worldW, worldH, offsetX: offset(frame.width, x, width, camera.x),
    offsetY: offset(frame.height, y, height, camera.y) };
}

export function zoomAt(frame: Frame, map: IslandSummary, camera: Camera, focus: Point, factor: number, bounds?: RectTuple): Camera {
  const zoom = Math.min(24, Math.max(1, camera.zoom * factor));
  const vp = viewport(frame, map, camera, bounds);
  const [x, y] = screenToWorld(focus.x, focus.y, vp);
  const ratio = zoom / camera.zoom;
  return { x: x + (frame.width / 2 - focus.x) / (vp.scale * ratio),
    y: y + (frame.height / 2 - focus.y) / (vp.scale * ratio), zoom };
}

export function cellLabel(point: Point, map: IslandSummary) {
  return [point.x, point.y].map((v) => Math.floor(v / map.tile_px)).join(', ');
}
