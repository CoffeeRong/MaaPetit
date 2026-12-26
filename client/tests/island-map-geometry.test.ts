import { describe, expect, it } from 'vitest';
import { worldToScreen, screenToWorld } from '@/island/minimapCanvas';
import type { IslandSummary, MinimapSnapshot } from '@/island/minimapTypes';
import { contains, liveSnapshot, mapState, rectangle, viewport, zoomAt } from '@/features/island-map/geometry';

const map: IslandSummary = {
  island_id: 'test', planet_name: '岛', updated_at: '', map_source: 'flat_cache', map_revision: 'r2',
  pano_w: 2080, pano_h: 1440, tile_px: 10, tree_count: 0, plain_count: 0, fruit_count: 0,
  has_scan: true, has_grid: true, has_preview: true, has_terrain: true,
};

describe('island coordinates', () => {
  it.each([{ width: 720, height: 405 }, { width: 1024, height: 640 }])('preserves cursor focus at $width', (frame) => {
    const initial = { x: 1040, y: 720, zoom: 1 };
    const point = [1080, 790] as const;
    const [x, y] = worldToScreen(...point, viewport(frame, map, initial));
    const next = zoomAt(frame, map, initial, { x, y }, 2);
    const [wx, wy] = screenToWorld(x, y, viewport(frame, map, next));
    expect(wx).toBeCloseTo(point[0]);
    expect(wy).toBeCloseTo(point[1]);
    expect(zoomAt(frame, map, next, { x, y }, 100).zoom).toBe(24);
  });

  it('normalizes reverse drags and rejects an empty margin or invalid point', () => {
    expect(rectangle({ x: 90, y: 40 }, { x: 20, y: 70 })).toEqual([20, 40, 70, 30]);
    for (const x of [-1, 2080, NaN, Infinity]) expect(contains(map, { x, y: 0 })).toBe(false);
  });

  it('exposes positioning only on fresh, active, matching live snapshots', () => {
    const snap = { island_id: 'test', map_revision: 'r2', active: true, pose: { confidence: 1 },
      updated_at_ms: 1000, pano_w: 2080, pano_h: 1440, gps: { mode: 'live' } } as MinimapSnapshot;
    expect(mapState(map, liveSnapshot(map, snap, 1000))).toBe('located');
    expect(liveSnapshot(map, snap, 9000)).toBeNull();
    for (const change of [{ active: false }, { map_revision: 'r1' }, { island_id: 'other' }, { pano_w: 100 }]) {
      expect(liveSnapshot(map, { ...snap, ...change }, 1001)).toBeNull();
    }
    expect(mapState(map, { ...snap, gps: { ...snap.gps!, mode: 'rehearse' } })).toBe('aligned');
    expect(mapState({ ...map, has_scan: false }, null)).toBe('terrain');
    expect(mapState({ ...map, map_revision: '' }, null)).toBe('updating');
    expect(mapState({ ...map, has_grid: false }, null)).toBe('missing');
  });
});
