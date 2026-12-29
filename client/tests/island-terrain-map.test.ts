import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ScanActions from '@/features/island-map/catalog/ScanActions';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

let root: Root;
let box: WorkbenchElement;
const close = vi.fn();
const openMap = vi.fn();
const requests: unknown[] = [];
const snapshots = [11, 22].map(map => ({ id: String(map).repeat(12), time: 123, map, layers: 3 }));
const buttons = (key: string) => box.elements('button').filter(el => el.textContent === 'islandMap.' + key);
const click = (key: string, index = 0) => act(async () => buttons(key)[index].click());

beforeEach(async () => {
  const { document } = makeWorkbenchDom();
  vi.clearAllMocks();
  requests.length = 0;
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', document);
  vi.stubGlobal('window', document.defaultView);
  const { createRoot } = await import('react-dom/client');
  box = document.createElement('div');
  document.body.appendChild(box);
  root = createRoot(box as unknown as HTMLElement);
  let access = 'ask';
  mockIPC((cmd, args) => {
    expect(cmd).toBe('island_scan_workspace');
    const { request } = args as { request: { action: string; id?: string; decision: string } };
    requests.push(request);
    if (request.action === 'cacheAccess') return { cacheAccess: access = request.decision };
    if (request.action === 'terrain') return { island: 'terrain_' + request.id };
    return {
      settings: { preset: 'standard', horizontal: 440, vertical: 215, settle: 280, snapshot: '', adaptive: true },
      snapshots: access === 'allowed' ? snapshots : [], cacheAccess: access, scans: [], events: [],
    };
  });
  await act(async () => root.render(createElement(ScanActions, { preview: null, refresh: vi.fn(), openMap })));
  Object.assign(box.elements('dialog')[0], { showModal: vi.fn(), close });
  await click('cacheAndScan');
});

afterEach(async () => {
  await act(async () => root.unmount());
  clearMocks();
  vi.unstubAllGlobals();
});

it('waits for permission and opens only the selected terrain map without starting a scan', async () => {
  expect(buttons('buildTerrain')).toHaveLength(0);
  expect(requests).toHaveLength(1);
  await click('cacheAllow');
  expect(buttons('buildTerrain')).toHaveLength(2);
  await click('buildTerrain', 1);
  expect(requests.at(-1)).toEqual({ action: 'terrain', id: snapshots[1].id });
  expect(openMap).toHaveBeenCalledWith('terrain_' + snapshots[1].id);
  expect(close).toHaveBeenCalledOnce();
});

it('requires saving or discarding edits before switching, then removes choices on revocation', async () => {
  await click('cacheAllow');
  await click('scanOptions');
  await click('custom');
  expect(buttons('snapshotList')[0].matches(':disabled')).toBe(true);
  expect(buttons('scanHistory')[0].matches(':disabled')).toBe(true);
  await click('discardScan');
  await click('snapshotList');
  expect(buttons('buildTerrain')).toHaveLength(2);
  await click('cacheRevoke');
  expect(buttons('buildTerrain')).toHaveLength(0);
  expect(openMap).not.toHaveBeenCalled();
});
