import { describe, expect, it } from 'vitest';
import {
  defaults, nearestSite, reviewed, siteState, toggleSite, visibleSites,
  type PatrolPreview, type Receipt, type Site,
} from '@/features/island-map/patrol';

const map = { island_id: 'island', map_revision: 'scan-1' };
const draft = defaults(map, 1, 'logging');
const a: Site = {
  id: 'a', x: 4, y: 2, stand: { x: 10, y: 10 }, category: 'plain',
  locked: false, state: 'pending', order: 1, heading: 35,
};
const b: Site = { ...a, id: 'b', x: 8, locked: true, state: 'excluded', order: undefined };
const preview: PatrolPreview = {
  token: 'token', sites: [a, b], start: { x: 1, y: 1 }, path: [], meters: 1,
};
const saved = { token: preview.token, selection: draft, status: null };

describe('island logging patrol', () => {
  it('defaults to ordinary trees without auto-eating and respects permanent exclusions', () => {
    expect(draft).toMatchObject({ species: 'plain', area: null, auto_eat: false, excluded: [] });
    expect(toggleSite(draft, b)).toBe(draft);
    const excluded = toggleSite(draft, a);
    expect(excluded.excluded).toEqual(['a']);
    expect(draft.excluded).toEqual([]);
    expect(toggleSite(excluded, a)).toEqual(draft);
  });

  it('hides the previous order when a selection changes', () => {
    expect(visibleSites(preview, [], draft)).toEqual(preview.sites);
    const changed = visibleSites(undefined, preview.sites, toggleSite(draft, a));
    expect(changed.every(site => site.order === undefined && site.state === 'excluded')).toBe(true);
    expect(visibleSites(undefined, changed, draft).map(s => s.state)).toEqual(['deferred', 'excluded']);
  });

  it('binds receipts to the reviewed map, settings and computed route', () => {
    expect(reviewed(preview, saved, draft)).toBe(true);
    expect(reviewed(undefined, saved, draft)).toBe(false);
    expect(reviewed(preview, { other: true }, draft)).toBe(false);
    expect(reviewed(preview, { ...saved, token: 'previous' }, draft)).toBe(false);
    for (const patch of [
      { island_id: 'other' }, { map_revision: 'scan-2' }, { overrides_revision: 2 },
      { limit: 2 }, { auto_eat: true }, { excluded: ['a'] },
    ]) expect(reviewed(preview, saved, { ...draft, ...patch })).toBe(false);
    expect(reviewed(preview, saved, { ...draft, area: [0, 0, 10, 20] })).toBe(false);
  });

  it('selects the closest tree within the hit radius and displays the current receipt', () => {
    expect(nearestSite(preview.sites, { x: 7, y: 2 }, 8)).toBe('b');
    expect(nearestSite(preview.sites, { x: 7, y: 2 }, 0.5)).toBeUndefined();
    const status: Receipt = {
      state: 'working', current: 'a', records: {}, done: 0, reason: '', elapsedMs: 0,
    };
    expect(siteState(a, status)).toBe('current');
    status.current = null;
    status.records.a = { state: 'done', swings: 3, picked: true, reason: '', elapsedMs: 5140 };
    expect(siteState(a, status)).toBe('done');
    expect(siteState(a, null)).toBe('pending');
  });
});
