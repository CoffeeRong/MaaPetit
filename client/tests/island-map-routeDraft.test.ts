import { describe, expect, it } from 'vitest';
import { makeItinerary, pointShifted } from '@/island/islandRoute';
import type { IslandSummary } from '@/island/minimapTypes';
import { emptyDraft, estimatedLength, favoritesKey, moveGoal, optimizeOrder, readDraft, saveDraft } from '@/features/island-map/routeDraft';

const map: IslandSummary = {
  island_id: 'A', planet_name: 'home', pano_w: 256, pano_h: 160, tile_px: 16, updated_at: '',
  has_scan: true, has_preview: true, has_terrain: true, has_grid: true, map_revision: 'a1',
  tree_count: 0, fruit_count: 0, plain_count: 0, map_source: 'pano',
};
const goals = [{ x: 232, y: 8 }, { x: 40, y: 8 }, { x: 180, y: 8 }, { x: 80, y: 8 }];
const draft = { ...emptyDraft(), start: { x: 8, y: 8 }, goals };
const saved = saveDraft(map, 'north', draft);

describe('route editing', () => {
  it('adjusts order without dropping or mutating a waypoint', () => {
    expect(moveGoal(goals, 1, -1)).toEqual([goals[1], goals[0], goals[2], goals[3]]);
    expect(moveGoal(goals, 0, -1)).toBe(goals);
    const optimized = optimizeOrder(draft);
    expect(estimatedLength(optimized)).toBeLessThan(estimatedLength(draft));
    expect(optimized.goals.map((goal) => goal.x)).toEqual([40, 80, 180, 232]);
    expect(draft.goals[0].x).toBe(232);
    expect(optimizeOrder({ ...draft, start: null }).goals[0]).toBe(goals[0]);
  });

  it('counts intermediate loops with or without an explicit return leg', () => {
    const single = { ...draft, goals: [{ x: 40, y: 8 }, { x: 72, y: 8 }], passes: 3 };
    expect(estimatedLength(single)).toBe(32 + 32 * 3 + 32 * 2);
    expect(estimatedLength({ ...single, returnToStart: true })).toBe(128 * 3);
  });

  it('persists per island, roundtrips a route and strips non-route input', () => {
    expect(favoritesKey('A')).not.toBe(favoritesKey('B'));
    const imported = readDraft(map, { ...saved, execute: true, session_id: 'x', draft: {
      ...draft, start: { ...draft.start, confidence: 1 }, action: 'start',
    } });
    expect(imported).toEqual(saved);
    expect(readDraft(map, { ...saved, revision: 'old' }).revision).toBe('old');
    expect(() => readDraft(map, { ...saved, island: 'B' })).toThrow('WrongIsland');
    expect(() => readDraft(map, { ...saved, width: 160 })).toThrow('WrongIsland');
  });

  it.each([{ goals: [] }, { goals: new Array(65).fill({ x: 1, y: 1 }) },
    { goals: [null] }, { goals: [{ x: Infinity, y: 1 }] }, { start: { x: 1, y: 160 } },
    { passes: 0 }, { passes: 21 }, { passes: 1.5 }, { returnToStart: 'true' }, { preferStairs: 'false' },
  ])('rejects malformed waypoints or patrol settings %j', (bad) => {
    expect(() => readDraft(map, { ...saved, draft: { ...draft, ...bad } })).toThrow();
  });

  it('keeps stair preference in saved routes, previews and navigation, including old favorites', () => {
    const old = readDraft(map, { ...saved, draft: { ...draft, preferStairs: undefined } });
    expect(old.draft.preferStairs).toBe(true);
    const restored = readDraft(map, saveDraft(map, 'jump', { ...draft, preferStairs: false })).draft;
    expect(makeItinerary(map, 4, goals, restored.start, restored).prefer_stairs).toBe(false);
    expect(makeItinerary(map, 4, goals, null, restored).prefer_stairs).toBe(false);
  });

  it('resolves a confirmed point independently from a simulated start', () => {
    expect(pointShifted({ x: 12, y: 8 }, { x: 8, y: 8 }, 16)).toBe(false);
    expect(pointShifted({ x: 12, y: 8 }, { x: 24, y: 8 }, 16)).toBe(true);
    expect(makeItinerary(map, 4, goals)).toEqual({
      island_id: 'A', map_revision: 'a1', overrides_revision: 4, start: null, goals,
      passes: 1, return_to_start: false, prefer_stairs: true,
    });
  });
});
