import { describe, expect, it } from 'vitest';
import type { RouteStatus } from '@/island/islandRoute';
import { worldToScreen, screenToWorld } from '@/island/minimapCanvas';
import type { IslandSummary, MinimapSnapshot } from '@/island/minimapTypes';
import { coveredRectangle } from '@/features/island-map/scanBounds';
import { contains, liveSnapshot, playerFix } from '@/island/mapCoordinates';
import { mapState, rectangle, viewport, zoomAt } from '@/features/island-map/geometry';

const map: IslandSummary = {
  island_id: 'test', planet_name: '岛', updated_at: '', map_source: 'flat_cache', map_revision: 'r2',
  pano_w: 2080, pano_h: 1440, tile_px: 10, tree_count: 0, plain_count: 0, fruit_count: 0,
  has_scan: true, has_grid: true, has_preview: true, has_terrain: true,
};

describe('scan presentation', () => {
  function image(width: number, height: number, visible: (x: number, y: number) => boolean, opaque = false) {
    const data = new Uint8ClampedArray(width * height * 4);
    for (let i = 0; i < width * height; i++) {
      const valid = visible(i % width, Math.floor(i / width));
      data[i * 4] = valid ? 100 : 0;
      data[i * 4 + 3] = valid || opaque ? 255 : 0;
    }
    return { width, height, data };
  }

  it.each([true, false])('finds straight sides in a tilted scan (opaque padding %s)', (opaque) => {
    const mask = image(40, 30, (x, y) => {
      const shift = Math.floor(y / 10);
      return y >= 2 && y < 29 && x >= 1 + shift && x < 37 + shift;
    }, opaque);
    expect(coveredRectangle(mask)).toEqual([3, 2, 34, 27]);
  });

  it('keeps full, missing and disconnected scans intact', () => {
    expect(coveredRectangle(image(32, 32, () => true))).toBeUndefined();
    expect(coveredRectangle(image(32, 32, () => false))).toBeUndefined();
    expect(coveredRectangle(image(32, 32, (x) => x !== 15))).toBeUndefined();
  });

  it('keeps picks in original world coordinates when fitting or zooming a cropped scan', () => {
    const frame = { width: 1072, height: 780 };
    const camera = { x: 1040, y: 720, zoom: 1 };
    const crop: [number, number, number, number] = [40, 85, 1960, 1300];
    const vp = viewport(frame, map, camera, crop);
    expect(vp.worldW).toBe(map.pano_w);
    expect(vp.worldH).toBe(map.pano_h);
    expect(worldToScreen(1020, 735, vp)).toEqual([536, 390]);
    expect(contains(map, { x: 39, y: 100 }, crop)).toBe(false);
    expect(contains(map, { x: 40, y: 85 }, crop)).toBe(true);
    expect(contains(map, { x: 2000, y: 85 }, crop)).toBe(false);
    const [x, y] = worldToScreen(1350, 840, vp);
    const zoom = zoomAt(frame, map, camera, { x, y }, 3, crop);
    const [u, v] = screenToWorld(x, y, viewport(frame, map, zoom, crop));
    expect(u).toBeCloseTo(1350);
    expect(v).toBeCloseTo(840);
  });
});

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

  it('chooses the player with a matching live pose or a recent locate-only receipt', () => {
    const snap = { island_id: 'test', map_revision: 'r2', active: true, pose: { x: 120, y: 85, confidence: .9 },
      updated_at_ms: 1000, pano_w: 2080, pano_h: 1440, gps: { mode: 'live' } } as MinimapSnapshot;
    const receipt: RouteStatus = {
      session_id: 'origin', seq: 1, island_id: 'test', map_revision: 'r2', overrides_revision: 4,
      done: 0, skipped: 0, remaining: 0, state: 'located', observed_at_ms: 950, player: { x: 2, y: 4 },
    };
    expect(playerFix(map, 4, snap, receipt, 1000)?.point).toBe(snap.pose);
    expect(playerFix(map, 4, snap, receipt, 6000)?.point).toBe(receipt.player);
    expect(playerFix(map, 4, snap, receipt, 30950)).toBeNull();
    expect(playerFix(map, 5, null, receipt, 1000)).toBeNull();
    for (const change of [{ active: false }, { map_revision: 'old' }, { gps: { mode: 'rehearse' } },
      { pose: { x: 10, y: 10, confidence: .4 } }, { pose: { x: 2080, y: 20, confidence: 1 } }]) {
      expect(playerFix(map, 4, { ...snap, ...change } as MinimapSnapshot, undefined, 1000)).toBeNull();
    }
    for (const change of [{ map_revision: 'r1' }, { island_id: 'other' }, { player: { x: -1, y: 0 } },
      { state: 'failed' as const }, { observed_at_ms: undefined }]) {
      expect(playerFix(map, 4, null, { ...receipt, ...change }, 1000)).toBeNull();
    }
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
    for (const has_grid of [true, false]) {
      expect(mapState({ ...map, map_source: 'visual', has_grid }, snap)).toBe('visual');
    }
  });
});
