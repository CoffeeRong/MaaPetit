import { describe, expect, it } from 'vitest';
import { frameAt, validReplay, type ReplayData } from '@/features/island-map/replay';

const sample: ReplayData = {
  elapsedMs: 600, truncated: false,
  positions: [[0, 1, 1], [250, 1, 2], [500, 2, 2]],
  events: [
    { at: 0, kind: 'plan', path: [[1, 1], [2, 2]] },
    { at: 250, kind: 'collision', point: [1, 3] },
    { at: 300, kind: 'replan', path: [[1, 2], [2, 2]] },
    { at: 600, kind: 'fix', point: [2, 2] },
  ],
};

describe('read-only navigation replay', () => {
  it('draws only the plans and positions available at the selected instant', () => {
    expect(validReplay(sample)).toBe(true);
    const frame = frameAt({ data: sample, cursor: 250 });
    expect(frame.trail).toEqual([[1, 1], [1, 2]]);
    expect(frame.events.map((e) => e.kind)).toEqual(['plan', 'collision']);
    expect(frameAt({ data: sample, cursor: 600 }).events).toHaveLength(4);
  });
  it('rejects broken samples, invalid times and malformed lines', () => {
    expect(validReplay({ ...sample, positions: [[0, 3, NaN]] })).toBe(false);
    expect(validReplay({ ...sample, positions: [[601, 1, 1]] })).toBe(false);
    expect(validReplay({ ...sample, events: [{ at: 0, kind: 'plan', path: [[NaN, 1]] }] })).toBe(false);
  });
});
