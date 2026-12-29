import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useIslandCatalog } from '@/features/island-map/catalog/useIslandCatalog';
import { makeWorkbenchDom } from './stubs/workbenchDom';

describe('unregistered scan preview', () => {
  let root: Root;
  let catalog: ReturnType<typeof useIslandCatalog>;
  let revision: string | null;
  let islands: { island_id: string; map_revision: string; tree_review_of?: string }[];
  let reads: unknown[];

  function Catalog() {
    catalog = useIslandCatalog();
    return null;
  }

  beforeEach(async () => {
    const dom = makeWorkbenchDom();
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', dom.document.defaultView);
    reads = [];
    islands = [];
    revision = 'attempt-A';
    mockIPC((cmd, args) => {
      if (cmd === 'list_cached_islands') return islands;
      if (cmd !== 'get_scan_preview') throw new Error(cmd);
      const requested = (args as { revision: string | null }).revision;
      reads.push(requested);
      if (!revision) return null;
      return { revision, modified_ms: 1000, image: requested ? 'mock PNG' : null };
    });
    const { createRoot } = await import('react-dom/client');
    root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
    await act(async () => root.render(createElement(Catalog)));
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    clearMocks();
    vi.unstubAllGlobals();
  });

  it('loads a failed first scan on demand and keeps it out of the island list', async () => {
    expect(reads).toEqual([null]);
    expect(catalog.islands).toEqual([]);
    expect(catalog.island).toBeUndefined();
    expect(await catalog.preview?.load()).toBe('mock PNG');
    expect(reads).toEqual([null, 'attempt-A']);
    expect(catalog.island).toBeUndefined();
  });

  it('discards a stale image and never replaces a verified map with the preview', async () => {
    const old = catalog.preview;
    islands = [{ island_id: 'home', map_revision: 'verified' }];
    revision = 'attempt-B';
    expect(await old?.load()).toBeNull();
    await act(async () => catalog.refresh());
    expect(catalog.preview?.revision).toBe('attempt-B');
    expect(catalog.island?.map_revision).toBe('verified');
    revision = null;
    await act(async () => catalog.refresh());
    expect(catalog.preview).toBeNull();
    expect(catalog.island?.map_revision).toBe('verified');
  });

  it('offers the registered copy without redirecting an active session away from its original', async () => {
    islands = [{ island_id: 'home', map_revision: 'previous' }];
    await act(async () => catalog.refresh());
    const copy = { island_id: 'copy', map_revision: 'new', tree_review_of: 'home' };
    islands = [copy, ...islands];
    await act(async () => catalog.refresh());
    expect(catalog.island?.island_id).toBe('home');
    expect(catalog.islands?.[0].tree_review_of).toBe('home');
    await act(async () => catalog.select(copy.island_id));
    expect(catalog.island?.map_revision).toBe('new');
    await act(async () => catalog.select('home'));
    expect(catalog.island?.map_revision).toBe('previous');
  });
});
