import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRouteEditor } from '@/features/island-map/useRouteEditor';
import type { IslandSummary } from '@/island/minimapTypes';
import type { Itinerary, RouteStatus } from '@/island/islandRoute';
import { makeWorkbenchDom } from './stubs/workbenchDom';

const ipc = vi.hoisted(() => ({ emitTo: vi.fn(), listen: vi.fn(), invoke: vi.fn() }));
vi.mock('@tauri-apps/api/event', () => ({ emitTo: ipc.emitTo, listen: ipc.listen }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: ipc.invoke }));

const island: IslandSummary = {
  island_id: 'A', planet_name: 'home', pano_w: 256, pano_h: 160, tile_px: 16, updated_at: '',
  has_scan: true, has_preview: true, has_terrain: true, has_grid: true, map_revision: 'a1',
  tree_count: 0, fruit_count: 0, plain_count: 0, map_source: 'pano',
};
const hint = { x: 72, y: 56 };
const goals = [{ x: 184, y: 72 }];

describe('desktop search area', () => {
  let root: Root;
  let editor: ReturnType<typeof useRouteEditor>;
  let receipt: (event: { payload: Partial<RouteStatus> }) => void;
  function Workspace() {
    editor = useRouteEditor(island, 0, false, null);
    return null;
  }

  beforeEach(async () => {
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(100_000);
    const dom = makeWorkbenchDom();
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', dom.document.defaultView);
    ipc.listen.mockImplementation(async (_, handler) => { receipt = handler; return () => {}; });
    ipc.invoke.mockImplementation(async (_, { route }: { route: Itinerary }) => ({
      goals: route.goals, start: route.start,
    }));
    const { createRoot } = await import('react-dom/client');
    root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
    await act(async () => root.render(createElement(Workspace)));
    await act(async () => editor.edit({ ...editor.draft, goals }));
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('guides location and launch, but never becomes a player fix, destination or simulation', async () => {
    await act(async () => editor.setSearchHint(hint));
    expect(editor.draft).not.toHaveProperty('search_hint');
    expect(editor.draft.start).toBeNull();
    expect(editor.canLaunch).toBe(false);
    await act(async () => editor.rehearse());
    expect(ipc.emitTo).toHaveBeenLastCalledWith('main', 'minimap:route-command', {
      action: 'locate', route: expect.objectContaining({ start: null, search_hint: hint, goals }),
    });
    const player = { x: 80, y: 22 };
    vi.setSystemTime(100_100);
    await act(async () => receipt({ payload: {
      island_id: 'A', map_revision: 'a1', overrides_revision: 0, state: 'located',
      observed_at_ms: 100_100, player,
    } }));
    expect(editor.plan?.start).toEqual(player);
    expect(editor.canLaunch).toBe(true);
    await act(async () => editor.launch());
    expect(ipc.emitTo).toHaveBeenLastCalledWith('main', 'minimap:route-command', {
      action: 'start', legacy: false, route: expect.objectContaining({ start: null, search_hint: hint, goals }),
    });
    expect(editor.searchHint).toBeUndefined();
    for (const [, { route }] of ipc.invoke.mock.calls) expect(route).not.toHaveProperty('search_hint');
  });

  it('invalidates a stale player fix when repicking and supports clearing the hint', async () => {
    await act(async () => receipt({ payload: {
      island_id: 'A', map_revision: 'a1', overrides_revision: 0, state: 'located',
      observed_at_ms: 99_900, player: { x: 12, y: 22 },
    } }));
    expect(editor.canLaunch).toBe(true);
    await act(async () => editor.setSearchHint(hint));
    expect(editor.needsLocation).toBe(true);
    expect(editor.canLaunch).toBe(false);
    await act(async () => editor.setSearchHint(null));
    expect(editor.searchHint).toBeUndefined();
    await act(async () => editor.edit({ ...editor.draft, start: hint }));
    expect(editor.canLaunch).toBe(false);
  });
});
