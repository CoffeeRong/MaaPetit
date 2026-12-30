import type { IslandSummary, MinimapSnapshot, RectTuple, ViewportTransform } from '@/island/minimapTypes';
import { screenToWorld } from '@/island/minimapCanvas';

export type Point = { x: number; y: number };
export type MapLayer = 'scan' | 'cache' | 'blend';
export type MapTool = 'point' | 'origin' | 'searchHint' | 'marker' | 'block' | 'area';
export type MapState = 'updating' | 'missing' | 'visual' | 'terrain' | 'scan' | 'aligned' | 'located';
export type Frame = { width: number; height: number };
export type Camera = Point & { zoom: number };

export function mapState(island: IslandSummary, snap: MinimapSnapshot | null): MapState {
  if (!island.map_revision) return 'updating';
  if (island.map_source === 'visual' && island.has_scan && island.pano_w && island.pano_h) return 'visual';
  if (!island.has_grid || !island.pano_w || !island.pano_h) return 'missing';
  if (!island.has_scan) return 'terrain';
  if (snap?.pose && snap.gps?.mode !== 'rehearse' && snap.pose.confidence > 0) return 'located';
  return island.has_terrain ? 'aligned' : 'scan';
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

export { cellLabel } from '@/island/mapCoordinates';
