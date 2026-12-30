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
let unsupportedScreen: number[] | null;
const snapshots = [11, 22].map((key, index) => ({ id: String(key).repeat(12), account: index + 1, time: 123, map: 7, layers: 3 }));
const preview = {
  preset: 'dense', native: [1600, 900], capture: null, squeeze: 1,
  step: [340, 160], gesture: [340, 160], native_step: [425, 200], settle: 350,
};
const readings = [
  { native: [1600, 900], capture: [1280, 720], game: '1600 × 900', frame: '1280 × 720' },
  { native: [1920, 1080], capture: [1280, 720], game: '1920 × 1080', frame: '1280 × 720' },
  { native: [1280, 720], capture: [1280, 720], game: '1280 × 720', frame: '1280 × 720' },
  { native: null, capture: [1280, 720], game: '—', frame: '1280 × 720' },
  { native: [2560, 1440], capture: undefined, game: '2560 × 1440', frame: '—' },
  { native: [0, 900], capture: [720], game: '—', frame: '—' },
];
const buttons = (key: string) => box.elements('button').filter(el => el.textContent === 'islandMap.' + key);
const click = (key: string, index = 0) => act(async () => buttons(key)[index].click());

beforeEach(async () => {
  const { document } = makeWorkbenchDom();
  vi.clearAllMocks();
  requests.length = 0;
  unsupportedScreen = null;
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
      snapshots: access === 'allowed' ? snapshots : [], cacheAccess: access,
      preview: unsupportedScreen ? null : preview, unsupportedScreen, events: [],
      scans: readings.map(({ native, capture }, index) => ({
        id: String(index), time: 123, island: 'demo', status: 'ready', tiles: 8,
        overlap: [0.5, 0.5], geometry: { ...preview, native, capture },
      })),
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

it('keeps the window estimate separate from a capture that has not happened', async () => {
  await click('scanOptions');
  expect(box.textContent).toContain('islandMap.gameWindow 1600 × 900');
  expect(box.textContent).toContain('islandMap.captureFrame islandMap.capturePending');
  expect(box.textContent).not.toContain('islandMap.captureFrame 1600 × 900');
  expect(requests).toHaveLength(1);
});

it('keeps independent scanning available with no consent and with multiple accounts', async () => {
  await click('scanOptions');
  expect(box.textContent).toContain('islandMap.visualHelp');
  await click('snapshotList');
  await click('cacheAllow');
  expect(box.textContent).toContain('islandMap.cacheAccount 1');
  expect(box.textContent).toContain('islandMap.cacheAccount 2');
  await click('scanOptions');
  expect(box.textContent).toContain('islandMap.visualHelp');
  expect(box.textContent).not.toContain('islandMap.ChooseSnapshot');
  expect(box.elements('option')[0].textContent).toBe('islandMap.visual');
  expect(requests).not.toContainEqual(expect.objectContaining({ action: 'terrain' }));
});

it('reports an unsupported game size without predicting a gesture or blocking offline maps', async () => {
  unsupportedScreen = [1680, 1050];
  await click('refresh');
  await click('scanOptions');
  expect(box.textContent).toContain('1680 × 1050');
  expect(box.textContent).toContain('islandMap.MapResolutionUnsupported');
  expect(box.textContent).not.toContain('islandMap.gesture');
  await click('snapshotList');
  await click('cacheAllow');
  expect(box.textContent).toContain('islandMap.snapshotHint');
  await click('buildTerrain');
  expect(openMap).toHaveBeenCalledWith('terrain_' + snapshots[0].id);
});

it('uses each scan’s two independent measurements without inferring either one', async () => {
  await click('scanHistory');
  const articles = box.elements('article');
  expect(articles).toHaveLength(readings.length);
  readings.forEach(({ game, frame }, index) => {
    expect(articles[index].textContent).toContain('islandMap.gameWindow ' + game);
    expect(articles[index].textContent).toContain('islandMap.captureFrame ' + frame);
    expect(articles[index].textContent).not.toContain('islandMap.capturePending');
  });
  expect(requests).toHaveLength(1);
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
