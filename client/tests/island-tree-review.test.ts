import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TreeReviewPanel from '@/features/island-map/catalog/TreeReviewPanel';
import { markTree, pickTree } from '@/island/treeReview';
import type { IslandSummary, MinimapTreeItem } from '@/island/minimapTypes';
import type { Atlas } from '@/island/useIslandAtlas';
import { makeWorkbenchDom, WorkbenchEvent, type WorkbenchElement } from './stubs/workbenchDom';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn() } }));

const trees = [
  { id: 'one', x: 40, y: 40, species: 'plain' },
  { id: 'two', x: 49, y: 40, species: 'fruit' },
] as MinimapTreeItem[];

it('picks the closest tree in screen space, including ignored markers', () => {
  expect(pickTree(trees, { x: 48, y: 40 }, 1)).toBe('two');
  expect(pickTree(trees, { x: 40, y: 47 }, 2)).toBeUndefined();
  const marks = markTree({ two: 'fruit' }, 'one', 'ignore');
  expect(markTree(marks, 'one')).toEqual({ two: 'fruit' });
  expect(marks).toEqual({ one: 'ignore', two: 'fruit' });
});

describe('tree review', () => {
  let root: Root;
  let box: WorkbenchElement;
  const save = vi.fn();
  const openCopy = vi.fn();
  const select = vi.fn();
  const calls: unknown[] = [];
  const button = (key: string) => box.elements('button').find(b =>
    (b.textContent || b.getAttribute('aria-label')) === 'islandMap.' + key)!;

  beforeEach(async () => {
    vi.clearAllMocks();
    calls.length = 0;
    const { document } = makeWorkbenchDom();
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', document);
    vi.stubGlobal('window', document.defaultView);
    mockIPC((cmd, args) => {
      expect(cmd).toBe('island_scan_workspace');
      const request = (args as { request: { action: string } }).request;
      calls.push(request);
      if (request.action === 'treeHistory') return { scans: [{ id: 'scan', time: 1000, tiles: 128 }], access: 'ask' };
      if (request.action === 'cacheAccess') return { cacheAccess: 'allowed' };
      return { island: 'copy', trees: 2, added: 0, lost: 0 };
    });
    const { createRoot } = await import('react-dom/client');
    box = document.createElement('div');
    document.body.appendChild(box);
    root = createRoot(box as unknown as HTMLElement);
    await act(async () => root.render(createElement(TreeReviewPanel, {
      island: { island_id: 'map', map_revision: 'v2', has_grid: true, tile_px: 16 } as IslandSummary,
      atlas: { scan: {}, trees, overrides: { revision: 7, tree_marks: { two: 'fruit' } } } as Atlas,
      selected: 'one', busy: false, save, select, openCopy, setBusy: vi.fn(),
    })));
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    clearMocks();
    vi.unstubAllGlobals();
  });

  it('marks only the selection and reruns the saved map with both revisions', async () => {
    await act(async () => button('notTree').click());
    expect(save).toHaveBeenCalledWith({ tree_marks: { one: 'ignore', two: 'fruit' } });
    await act(async () => button('treeNext').click());
    expect(select).toHaveBeenCalledWith('two');
    await act(async () => button('redetectCopy').click());
    expect(calls).toEqual([
      { action: 'treeHistory', island: 'map' },
      { action: 'redetectTrees', island: 'map', revision: 'v2', edits: 7, id: null },
    ]);
    expect(openCopy).toHaveBeenCalledWith('copy');
  });

  it.each([
    ['visual', false, true, true],
    ['visual', true, false, false],
    ['pano', false, true, false],
    ['pano', true, true, true],
    ['game_cache', true, false, false],
  ] as const)('saved %s with grid=%s and pixels=%s can redetect=%s', async (map_source, has_grid, pixels, ready) => {
    await act(async () => root.render(createElement(TreeReviewPanel, {
      island: { island_id: 'map', map_revision: 'v2', map_source, has_grid, tile_px: 16 } as IslandSummary,
      atlas: { scan: pixels ? {} : null, trees, overrides: { revision: 7 } } as Atlas,
      busy: false, save, select, openCopy, setBusy: vi.fn(),
    })));
    expect(button('redetectCopy').matches(':disabled')).toBe(!ready);
    if (ready) {
      await act(async () => button('redetectCopy').click());
      expect(calls[1]).toEqual({ action: 'redetectTrees', island: 'map', revision: 'v2', edits: 7, id: null });
      expect(openCopy).toHaveBeenCalledWith('copy');
    }
  });

  it('requires separate terrain permission for the pending scan', async () => {
    const source = box.elements('select')[1];
    source.value = 'scan';
    await act(async () => { source.dispatchEvent(new WorkbenchEvent('change')); });
    expect(button('redetectCopy').matches(':disabled')).toBe(true);
    expect(calls).toHaveLength(1);
    await act(async () => button('cacheAllow').click());
    expect(calls[1]).toEqual({ action: 'cacheAccess', decision: 'allowed' });
    expect(button('redetectCopy').matches(':disabled')).toBe(false);
    expect(openCopy).not.toHaveBeenCalled();
    await act(async () => button('redetectCopy').click());
    expect(calls[2]).toEqual({ action: 'redetectTrees', island: 'map', revision: 'v2', edits: 7, id: 'scan' });
  });
});
