import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  copy: vi.fn(async (_text: string) => true),
  start: vi.fn(async (_code: string, _label?: string) => true),
  warning: vi.fn(),
}));

vi.mock('../src/components/aggregator/aggregatorUtils', () => ({ copyTextToClipboard: mocks.copy }));
vi.mock('../src/services/starVisitService', () => ({ startOneClickStarVisit: mocks.start }));
vi.mock('sonner', () => ({ toast: { warning: mocks.warning } }));
vi.mock('../src/i18n', () => ({ default: { t: (key: string) => key } }));

import {
  STAR_VISIT_COPY_SKIP_KEY,
  cancelStarVisitCopy,
  confirmStarVisitCopy,
  copyConfirmSkippedToday,
  localDateKey,
  requestOneClickStarVisit,
  skipCopyConfirmToday,
  useStarVisitCopyConfirm,
} from '../src/services/starVisitCopyConfirm';

const values = new Map<string, string>();
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  values.clear();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
  });
  mocks.copy.mockReset().mockResolvedValue(true);
  mocks.start.mockReset().mockResolvedValue(true);
  mocks.warning.mockReset();
  useStarVisitCopyConfirm.setState({ request: null });
});

describe('one-click visit clipboard confirmation', () => {
  it('uses the local calendar date for "today"', () => {
    expect(localDateKey(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
    skipCopyConfirmToday(new Date(2026, 11, 18, 9));
    expect(values.get(STAR_VISIT_COPY_SKIP_KEY)).toBe('2026-12-18');
    expect(copyConfirmSkippedToday(new Date(2026, 11, 18, 23, 59))).toBe(true);
    expect(copyConfirmSkippedToday(new Date(2026, 11, 19, 0, 1))).toBe(false);
  });

  it('asks first and copies nothing until confirmed', async () => {
    requestOneClickStarVisit('AB12CD34', '花房主理人');
    expect(useStarVisitCopyConfirm.getState().request).toEqual({ code: 'AB12CD34', targetLabel: '花房主理人' });
    expect(mocks.copy).not.toHaveBeenCalled();

    cancelStarVisitCopy();
    await flush();
    expect(useStarVisitCopyConfirm.getState().request).toBeNull();
    expect(mocks.copy).not.toHaveBeenCalled();
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it('copies the code before starting the visit once confirmed', async () => {
    requestOneClickStarVisit('AB12CD34', '花房主理人');
    confirmStarVisitCopy(false);
    await flush();
    expect(mocks.copy).toHaveBeenCalledWith('AB12CD34');
    expect(mocks.start).toHaveBeenCalledWith('AB12CD34', '花房主理人');
    expect(mocks.copy.mock.invocationCallOrder[0]).toBeLessThan(mocks.start.mock.invocationCallOrder[0]);
    expect(values.has(STAR_VISIT_COPY_SKIP_KEY)).toBe(false);
  });

  it('skips the dialog for the rest of the day after "don\'t ask again today"', async () => {
    requestOneClickStarVisit('AB12CD34');
    confirmStarVisitCopy(true);
    await flush();
    expect(values.get(STAR_VISIT_COPY_SKIP_KEY)).toBe(localDateKey());

    mocks.copy.mockClear();
    mocks.start.mockClear();
    requestOneClickStarVisit('EF56GH78', '菜农');
    await flush();
    expect(useStarVisitCopyConfirm.getState().request).toBeNull();
    expect(mocks.copy).toHaveBeenCalledWith('EF56GH78');
    expect(mocks.start).toHaveBeenCalledWith('EF56GH78', '菜农');
  });

  it('still starts the visit with a warning when copying fails', async () => {
    mocks.copy.mockResolvedValue(false);
    requestOneClickStarVisit('AB12CD34');
    confirmStarVisitCopy(false);
    await flush();
    expect(mocks.warning).toHaveBeenCalledWith('aggregator.starVisit.copyFailed');
    expect(mocks.start).toHaveBeenCalledWith('AB12CD34', undefined);
  });

  it('keeps asking when the date cannot be saved', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('denied'); },
      setItem: () => { throw new Error('denied'); },
    });
    expect(() => skipCopyConfirmToday()).not.toThrow();
    expect(copyConfirmSkippedToday()).toBe(false);
  });
});
