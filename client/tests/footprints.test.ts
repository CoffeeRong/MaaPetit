import { describe, expect, it } from 'vitest';
import { footprintGroups, footprints, stageCount } from '@/catalog/footprints';
import { browseFootprints, cardReward, changeFootprintFilters, footprintView, totalReward } from '@/records/footprintBrowse';
import { emptySelection, replaceRow, toggleTag } from '@/records/handbookFilters';
import { journalOf, suggestions, type Card, type Journal } from '@/records/footprints';

const at = '2027-01-01T00:00:00Z';
const card = (stage: number, current: number | null): Card => ({
  at, state: 'progress', cleared: stage - 1, current, stage, stamp: null,
});
const cards: Journal['cards'] = {
  FP001: { ...card(2, null), state: 'ready' },
  FP050: card(5, 176), FP038: card(1, 0), FP059: card(2, 2), FP075: card(2, 3),
};
const scan = { at, last_full: at, whole: true, seen: Object.keys(cards), unclear: [], groups: {} };
const journal: Journal = { sort: null, scan, cards };

describe('permanent footprint observations', () => {
  it('keeps a single shared directory including hidden entries', () => {
    expect([footprintGroups.length, footprints.length, stageCount]).toEqual([16, 78, 254]);
    const { rows } = journalOf(null);
    expect(rows.every(row => row.status === 'unknown')).toBe(true);
    expect(browseFootprints(rows, emptySelection(), '', false).statuses).toEqual(['unknown']);
    expect(browseFootprints(rows, replaceRow(emptySelection(), 'secret', ['yes']), '', false).found).toHaveLength(13);
    expect(browseFootprints(rows, emptySelection(), '染色', false).found).toHaveLength(2);
  });
  it('counts collapsed entries and keeps secret, path and status independent', () => {
    const stamped: Card = { ...card(1, null), state: 'stamped', stage: null, cleared: 1 };
    const seen = [...scan.seen, 'FP003', 'FP009'];
    const { rows } = journalOf({ ...journal, scan: { ...scan, seen }, cards: { ...cards, FP003: stamped, FP009: stamped } });
    const empty = emptySelection();
    const all = browseFootprints(rows, empty, '', false);
    expect(all.totals.category).toBe(78);
    expect(all.folded).toBe(11);
    expect(all.found).toHaveLength(67);
    expect(all.counts.status.get('hidden')).toBe(11);
    const secret = replaceRow(empty, 'secret', ['yes']);
    const path = changeFootprintFilters(replaceRow(secret, 'category', ['拾光之路']), 'category');
    const result = browseFootprints(rows, path, '', false);
    expect(result.found).toHaveLength(3);
    expect(result.folded).toBe(0);
    expect(result.counts.status.get('stamped')).toBe(2);
    expect(result.counts.status.get('progress')).toBe(0);
    expect(result.statuses).toEqual(all.statuses);
    const zero = toggleTag(path, 'status', 'progress', false, true);
    const none = browseFootprints(rows, zero, '', false);
    expect(footprintView(none, 'ratio', 'default').items).toEqual([]);
    expect(none.counts.status.get('stamped')).toBe(2);
    expect(toggleTag(zero, 'status', 'progress', false, true)).toEqual(path);
    const done = toggleTag(zero, 'status', 'stamped', false, true);
    expect(browseFootprints(rows, done, '', false).found).toHaveLength(2);
    const locked = toggleTag(done, 'status', 'hidden', false, true);
    expect(browseFootprints(rows, locked, '', false).found.map(row => row.item.key)).toEqual(['FP006']);
    expect(browseFootprints(rows, replaceRow(locked, 'category'), '', false).found).toHaveLength(11);
    expect(browseFootprints(rows, replaceRow(path, 'category'), '', false).found).toHaveLength(13);
  });

  it('shares parent counts, exclusion and pinyin with the other handbooks', () => {
    const { rows } = journalOf(journal);
    const empty = emptySelection();
    const search = (query: string) => browseFootprints(rows, empty, query, false).found;
    expect(browseFootprints(rows, empty, '', false).counts.secret.get('yes')).toBe(13);
    expect(search('家具收藏家')).toEqual(search('jjscj'));
    expect(search('jjscj')).toHaveLength(1);
    const fish = replaceRow(empty, 'group', ['鱼的足迹']);
    const filtered = browseFootprints(rows, fish, '', true);
    expect(filtered.found).toHaveLength(3);
    expect(filtered.counts.category.get('生活之路')).toBe(12);
    const next = changeFootprintFilters(replaceRow(fish, 'category', ['生活之路']), 'category');
    expect(next.tags.group).toBeUndefined();
    const avoid = toggleTag(next, 'status', 'progress', true);
    expect(browseFootprints(rows, avoid, '', true).found.every(r => r.status !== 'progress')).toBe(true);
  });

  it('switches between the whole catalog, progress and claimable entries without changing the query', () => {
    const { rows } = journalOf(journal);
    const empty = emptySelection();
    const active = replaceRow(empty, 'status', ['progress']);
    const ready = replaceRow(empty, 'status', ['ready']);
    const whole = browseFootprints(rows, empty, '', true);
    expect(whole.found).toHaveLength(78);
    expect(whole.progress).toBe(false);
    const result = browseFootprints(rows, active, '', true);
    expect(result.progress).toBe(true);
    expect(result.points).toEqual(['200', '300']);
    expect(result.luca).toEqual(['1', '2', '8']);
    expect(result.canReveal).toBe(false);
    expect(result.counts.status.get('ready')).toBe(1);
    const ranked = footprintView(result, 'ratio', 'default');
    expect(ranked.items).toHaveLength(4);
    expect(ranked.items[0].item.key).toBe('FP050');
    expect(ranked.rewards).toEqual({ points: 1000, luca: 13 });
    expect(browseFootprints(rows, ready, '', true).found.map(r => r.item.key)).toEqual(['FP001']);
    expect(browseFootprints(rows, active, '染色', true).found.map(r => r.item.key)).toEqual(['FP038']);
    expect(browseFootprints(rows, empty, '染色', true).found).toHaveLength(2);
  });

  it('counts and filters in-progress goals by the next reward, including zero progress', () => {
    const { rows } = journalOf(journal);
    const active = replaceRow(emptySelection(), 'status', ['progress']);
    const reward = replaceRow(active, 'luca', ['1']);
    const result = browseFootprints(rows, reward, '', true);
    expect(result.found.map(r => r.item.key)).toEqual(['FP038']);
    expect(footprintView(result, 'gap', 'default').rewards).toEqual({ points: 200, luca: 1 });
  });

  it('distinguishes the next reward, pending claim and catalog preview from the detail total', () => {
    const { rows } = journalOf(journal);
    const furniture = rows.find(row => row.item.key === 'FP075')!;
    const ready = rows.find(row => row.item.key === 'FP001')!;
    expect(cardReward(furniture)).toMatchObject({ kind: 'nextStage', level: { tier: 2, footprints: 200, luca: 2 } });
    expect(totalReward(furniture)).toEqual({ points: 600, luca: 6 });
    expect(cardReward(ready)).toMatchObject({ kind: 'ready', level: { tier: 2 } });
    expect(cardReward({ ...ready, reward: undefined })).toBeUndefined();
    for (const status of ['hidden', 'gated', 'unknown'] as const) {
      expect(cardReward({ ...furniture, status })).toMatchObject({ kind: 'firstStage', level: { tier: 1 } });
    }
    for (const status of ['stamped', 'old', 'review'] as const) {
      expect(cardReward({ ...furniture, status })).toBeUndefined();
    }
  });

  it('preserves stage when furniture is put away and keeps zero distinct from unknown', () => {
    const { rows } = journalOf(journal);
    const by = (key: string) => rows.find(r => r.item.key === key);
    expect(by('FP075')).toMatchObject({ gap: 17, card: { cleared: 1 }, reward: { footprints: 200, luca: 2 } });
    expect(by('FP038')).toMatchObject({ gap: 10, ratio: 0 });
    expect(by('FP006')).toMatchObject({ status: 'hidden', gap: null });
    expect(by('FP001')).toMatchObject({ status: 'ready', gap: null });
    expect(suggestions(rows, 'gap').items[0].item.key).toBe('FP059');
    expect(suggestions(rows, 'ratio').items[0].item.key).toBe('FP050');
    expect(suggestions(rows, 'luca').items[0].item.key).toBe('FP050');
    expect(suggestions(rows, 'gap').rewards).toEqual({ points: 1000, luca: 13 });
  });
  it('never ranks stale observations or declares an absent hidden item from a partial scan', () => {
    const { rows, totals } = journalOf({ ...journal, scan: { ...scan, whole: false, seen: ['FP075'], unclear: ['FP038'] } });
    expect(rows.some(r => r.status === 'ready')).toBe(false);
    expect(suggestions(rows, 'ratio').items).toHaveLength(1);
    expect(rows.find(r => r.item.key === 'FP006')?.status).toBe('unknown');
    expect(totals).toBeNull();
    expect(browseFootprints(rows, emptySelection(), '', false).statuses).not.toContain('hidden');
  });
});
