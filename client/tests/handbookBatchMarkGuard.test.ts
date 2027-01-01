import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CreatureWorkbenchModal } from '@/features/creatures/CreatureWorkbenchModal';
import { FlowerWorkbenchModal } from '@/features/flowers/FlowerWorkbenchModal';
import { NeighborWorkbenchModal } from '@/features/neighbors/NeighborWorkbenchModal';
import { StarseaWorkbenchModal } from '@/features/starsea/StarseaWorkbenchModal';
import { flowerKey, getFamilyColorTiers } from '@/catalog/flowerHybrid';
import { neighbors } from '@/catalog/handbookNeighbors';
import i18n, { setLanguage } from '@/i18n';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, WorkbenchEvent, type WorkbenchElement } from './stubs/workbenchDom';

const toastMocks = vi.hoisted(() => ({
  success: vi.fn(),
  info: vi.fn(),
  dismiss: vi.fn(),
}));

vi.mock('sonner', () => ({
  toast: toastMocks,
}));

vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/utils/hostClient', async (original) => {
  const { toldRecord, withRecords } = await import('./stubs/accountRecord');
  // Of the neighbors nothing is recorded, and that is known
  const neighbors = withRecords({ read: (_, account) => toldRecord(account ?? 'CN:500000001', { found: {}, settled: {}, sent: {} }) }, await original<object>());
  return (await import('./stubs/marksHost')).withMarks(neighbors);
});

interface ToastActionOption {
  duration?: number;
  action?: {
    label: string;
    onClick: () => void;
  };
}

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;
let onClose: ReturnType<typeof vi.fn<() => void>>;

function createMemoryStorage(backing: Map<string, string>): Storage {
  return {
    get length() {
      return backing.size;
    },
    clear() {
      backing.clear();
    },
    getItem(key: string) {
      return backing.has(key) ? backing.get(key)! : null;
    },
    key(index: number) {
      return Array.from(backing.keys())[index] ?? null;
    },
    removeItem(key: string) {
      backing.delete(key);
    },
    setItem(key: string, value: string) {
      backing.set(key, String(value));
    },
  };
}

beforeEach(async () => {
  setLanguage('zh-CN');
  toastMocks.success.mockReset();
  toastMocks.info.mockReset();
  toastMocks.dismiss.mockReset();
  let nextToastId = 1;
  toastMocks.success.mockImplementation(() => nextToastId++);

  freshMarks();
  dom = makeWorkbenchDom();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('localStorage', createMemoryStorage(new Map()));
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  onClose = vi.fn();

  const container = dom.document.body.appendChild(dom.document.createElement('div'));
  const { createRoot } = await import('react-dom/client');
  root = createRoot(container as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
});

async function render(element: React.ReactElement) {
  await React.act(async () => root.render(element));
  dom.flushFrames();
}

const buttons = () => dom.document.body.elements('button');
const text = (element: WorkbenchElement) => element.textContent.trim();

/** Whether the button would mark or clear now. */
const batchAction = () => batchButton().getAttribute('data-batch-action');

function batchButton() {
  const target = buttons().find(
    (entry) => entry.getAttribute('data-testid') === 'handbook-batch-mark-btn',
  );
  expect(target, 'handbook-batch-mark-btn').toBeDefined();
  return target!;
}

function button(match: string | RegExp) {
  const target = buttons().find((entry) =>
    typeof match === 'string' ? text(entry) === match : match.test(text(entry)),
  );
  expect(target, `button ${match}`).toBeDefined();
  return target!;
}

function confirmDialogs() {
  return dom.document.body
    .elements('div')
    .filter(
      (entry) =>
        entry.getAttribute('role') === 'dialog' &&
        entry.getAttribute('aria-label') === i18n.t('handbook.batchClearConfirmTitle'),
    );
}

async function click(target: WorkbenchElement) {
  await React.act(async () => target.click());
  dom.flushFrames();
}

async function escape() {
  await React.act(async () => dom.document.escape());
  dom.flushFrames();
}

async function pressEnter() {
  await React.act(async () => {
    dom.document.dispatchEvent(new WorkbenchEvent('keydown', 'Enter'));
  });
  dom.flushFrames();
}

/** What the record of the account has marked in a handbook */
const recorded = (handbook: string): string[] => marksHost.marked(handbook);

function lastToastUndo(): () => void {
  const calls = toastMocks.success.mock.calls;
  expect(calls.length).toBeGreaterThan(0);
  const options = calls[calls.length - 1][1] as ToastActionOption | undefined;
  expect(options?.action?.label).toBe(i18n.t('handbook.batchUndo'));
  return options!.action!.onClick;
}

describe('handbook batch mark/clear guard (#996)', () => {
  it('only marks and clears the seasonal results, preserving hidden progress through undo', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
    marksHost.mark('creature', ['41009', '41298']);
    await render(React.createElement(CreatureWorkbenchModal, { open: true, onClose, variant: 'page' }));
    await click(batchButton());
    const marked = recorded('creature');
    expect(marked).toHaveLength(256);
    expect(marked).toContain('41009');
    expect(marked).not.toContain('41058');
    await React.act(async () => lastToastUndo()());
    expect(new Set(recorded('creature'))).toEqual(new Set(['41009', '41298']));

    await click(batchButton());
    await click(batchButton());
    await click(button(i18n.t('handbook.batchClearConfirmAction', { count: 255 })));
    expect(recorded('creature')).toEqual(['41009']);
    await React.act(async () => lastToastUndo()());
    expect(new Set(recorded('creature'))).toEqual(new Set(marked));
  });

  it('protects scanned creature progress from accidental batch clear, supports undo on mark and clear, and ignores Enter on confirm dialog', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
    const handbook = 'creature';
    const scannedIds = ['41077', '41079', '41080', '41081', '41083'];
    const winterCount = 255;
    marksHost.mark(handbook, scannedIds);

    await render(React.createElement(CreatureWorkbenchModal, { open: true, onClose, variant: 'page' }));

    // 1. Button starts in batch-mark mode with clear non-filter wording.
    expect(batchAction()).toBe('mark');
    expect(text(batchButton())).not.toContain('取消筛选');
    expect(batchButton().getAttribute('data-batch-action')).toBe('mark');

    // 2. Normal batch mark marks all remaining visible creatures and offers delta undo.
    await click(batchButton());
    expect(recorded(handbook)).toHaveLength(winterCount);
    expect(batchAction()).toBe('clear');
    expect(text(batchButton())).not.toContain('取消筛选');
    expect(batchButton().getAttribute('data-batch-action')).toBe('clear');
    expect(batchButton().className).toContain('text-error');

    const addedCount = winterCount - scannedIds.length;
    expect(toastMocks.success).toHaveBeenLastCalledWith(
      i18n.t('handbook.batchMarkedToast', { count: addedCount }),
      expect.objectContaining({ duration: 8000 }),
    );

    // Undo after batch mark removes ONLY the newly added items and preserves the 5 scanned ones.
    const undoMark = lastToastUndo();
    await React.act(async () => undoMark());
    dom.flushFrames();
    expect(new Set(recorded(handbook))).toEqual(new Set(scannedIds));
    expect(batchAction()).toBe('mark');

    // Re-apply batch mark so all are marked and we can test the clear guard.
    await click(batchButton());
    expect(recorded(handbook)).toHaveLength(winterCount);

    // 3. Clicking clear does NOT immediately wipe progress; it opens ConfirmDialog.
    await click(batchButton());
    expect(recorded(handbook)).toHaveLength(winterCount);
    expect(confirmDialogs()).toHaveLength(1);
    expect(text(confirmDialogs()[0])).toContain(
      i18n.t('handbook.batchClearConfirmMessage', { count: winterCount }),
    );
    // Initial focus rests safely on Cancel, and pressing Enter must NOT trigger destructive confirm.
    const cancelBtn = button(i18n.t('common.cancel'));
    expect(dom.document.activeElement).toBe(cancelBtn);
    await pressEnter();
    expect(confirmDialogs()).toHaveLength(1);
    expect(recorded(handbook)).toHaveLength(winterCount);

    // 4. Pressing Escape cancels only the confirm dialog without closing the parent modal or clearing data.
    await escape();
    expect(confirmDialogs()).toHaveLength(0);
    expect(onClose).not.toHaveBeenCalled();
    expect(recorded(handbook)).toHaveLength(winterCount);

    // 5. Clicking Cancel also keeps all progress intact.
    await click(batchButton());
    expect(confirmDialogs()).toHaveLength(1);
    await click(button(i18n.t('common.cancel')));
    expect(confirmDialogs()).toHaveLength(0);
    expect(recorded(handbook)).toHaveLength(winterCount);

    // 6. Explicitly confirming clears progress and provides one-click Undo to restore all entries.
    await click(batchButton());
    const confirmBtn = button(
      i18n.t('handbook.batchClearConfirmAction', { count: winterCount }),
    );
    expect(confirmBtn.className).toContain('mp-btn-danger');
    await click(confirmBtn);

    expect(confirmDialogs()).toHaveLength(0);
    expect(recorded(handbook)).toHaveLength(0);
    expect(batchAction()).toBe('mark');
    expect(toastMocks.success).toHaveBeenLastCalledWith(
      i18n.t('handbook.batchClearedToast', { count: winterCount }),
      expect.objectContaining({ duration: 8000 }),
    );

    const undoClear = lastToastUndo();
    await React.act(async () => undoClear());
    dom.flushFrames();
    expect(recorded(handbook)).toHaveLength(winterCount);
    expect(batchAction()).toBe('clear');

    // Second undo click is a no-op (idempotent).
    const infoCallsBefore = toastMocks.info.mock.calls.length;
    await React.act(async () => undoClear());
    expect(toastMocks.info.mock.calls.length).toBe(infoCallsBefore);
  });

  it('does not say that all are marked when that was not saved', async () => {
    await render(React.createElement(CreatureWorkbenchModal, { open: true, onClose, variant: 'page' }));
    marksHost.unwritable = 'disk full';
    toastMocks.success.mockClear();
    await click(batchButton());
    expect([recorded('creature'), batchAction(), toastMocks.success.mock.calls]).toEqual([[], 'mark', []]);
  });

  it('keeps undo working when clearing empties the filtered "owned" view', async () => {
    const handbook = 'neighbor';
    const initialMet = neighbors.slice(0, 3).map((item) => item.id);
    marksHost.mark(handbook, initialMet);

    await render(React.createElement(NeighborWorkbenchModal, { open: true, onClose, variant: 'page' }));

    // Filter to "met" (已认识): all 3 visible items are owned, so button enters clear mode.
    await click(button(`${i18n.t('handbook.met')} 3`));
    expect(batchAction()).toBe('clear');

    // Single click must NOT wipe the 3 met neighbors.
    await click(batchButton());
    expect(confirmDialogs()).toHaveLength(1);
    expect(recorded(handbook)).toHaveLength(3);

    // Confirm clears all 3; visible list becomes empty, button hides, yet component stays mounted for Undo!
    await click(button(i18n.t('handbook.batchClearConfirmAction', { count: 3 })));
    expect(recorded(handbook)).toHaveLength(0);
    expect(
      buttons().some((entry) => entry.getAttribute('data-testid') === 'handbook-batch-mark-btn'),
    ).toBe(false);

    // Clicking Undo in the toast still restores all 3 met neighbors.
    const undoClear = lastToastUndo();
    await React.act(async () => undoClear());
    dom.flushFrames();
    expect(new Set(recorded(handbook))).toEqual(new Set(initialMet));
    expect(batchAction()).toBe('clear');
  });

  it('enforces the same confirmation guard and undo flow in FlowerWorkbenchModal and fixes empty-list label', async () => {
    const handbook = 'flower';
    const moonRoseTiers = getFamilyColorTiers('moon_rose');
    const moonRoseKeys = moonRoseTiers.map(({ color }) => flowerKey('moon_rose', color));
    // Start with only the first color owned.
    marksHost.mark(handbook, [moonRoseKeys[0]]);

    await render(React.createElement(FlowerWorkbenchModal, { open: true, onClose, variant: 'page' }));

    expect(batchAction()).toBe('mark');

    // Batch mark fills all colors of the selected family.
    await click(batchButton());
    expect(new Set(recorded(handbook))).toEqual(new Set(moonRoseKeys));
    expect(batchAction()).toBe('clear');

    // Clicking clear opens confirmation dialog and does NOT delete owned flowers immediately.
    await click(batchButton());
    expect(confirmDialogs()).toHaveLength(1);
    expect(new Set(recorded(handbook))).toEqual(new Set(moonRoseKeys));

    // Confirming clears all visible moon_rose colors; undo brings them back.
    await click(button(i18n.t('handbook.batchClearConfirmAction', { count: moonRoseKeys.length })));
    expect(recorded(handbook)).toHaveLength(0);

    const undoClear = lastToastUndo();
    await React.act(async () => undoClear());
    dom.flushFrames();
    expect(new Set(recorded(handbook))).toEqual(new Set(moonRoseKeys));

    // Searching for a nonexistent flower empties visibleColors; button stays disabled with markAll label (not unmarkAll).
    const search = dom.document.body
      .elements('input')
      .find((entry) => entry.getAttribute('placeholder') === i18n.t('flowerWorkbench.searchPlaceholder'))!;
    expect(search).toBeDefined();
    await React.act(async () => search.input('zzz-nonexistent-flower'));
    dom.flushFrames();
    expect(batchButton().getAttribute('disabled')).not.toBeNull();
    expect(batchAction()).toBe('mark');
  });

  it('marks the visible Starsea islets visited without marking their creatures collected', async () => {
    await render(React.createElement(StarseaWorkbenchModal, { open: true, onClose, variant: 'page' }));
    expect(batchAction()).toBe('mark');
    await click(batchButton());
    expect(recorded('islet').length).toBeGreaterThan(0);
    expect(batchAction()).toBe('clear');
    // Visiting an islet says nothing about catching what lives there.
    expect(recorded('creature')).toEqual([]);
  });

  it.each(['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'vi-VN'] as const)('explains the effect of unmarking neighbors in %s', async (language) => {
    setLanguage(language);
    const handbook = 'neighbor';
    const allIds = neighbors.map((item) => item.id);
    marksHost.mark(handbook, allIds);

    await render(React.createElement(NeighborWorkbenchModal, { open: true, onClose }));

    expect(text(batchButton())).toBe(i18n.t('handbook.unmarkAll', { count: allIds.length }));
    await click(batchButton());
    expect(confirmDialogs()).toHaveLength(1);
    const message = i18n.t('handbook.unmarkMetMessage', { count: allIds.length });
    expect(message).toContain(String(allIds.length));
    expect(text(confirmDialogs()[0])).toContain(message);
    await click(button(i18n.t('common.cancel')));
    expect(confirmDialogs()).toHaveLength(0);
    expect(recorded(handbook)).toHaveLength(allIds.length);
    expect(recorded('neighbor-unmet')).toHaveLength(0);
  });
});
