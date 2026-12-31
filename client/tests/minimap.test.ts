import { resolveMinimapStatus } from '@/windows/minimapStatus';
import { computeViewportTransform, screenToWorld, worldToScreen } from '@/island/minimapCanvas';
import type { Itinerary, RouteCommand } from '@/island/islandRoute';
import type { MinimapSnapshot } from '@/island/minimapTypes';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { ScanProgress } from '@/windows/ScanProgress';
import { emit } from '@tauri-apps/api/event';
import { clearMocks, mockIPC, mockWindows } from '@tauri-apps/api/mocks';
import i18n from '@/i18n';
import { makeWorkbenchDom, WorkbenchEvent } from './stubs/workbenchDom';
import * as textTooltip from '@/utils/textTooltip';
import { formatMinimapPoseDisplay } from '@/windows/minimapPoseFormat';
import { DEFAULT_MINIMAP_SETTINGS, type MinimapPose } from '@/island/minimapTypes';
import type { ProjectInterface, SelectedTask } from '@/types/interface';
import { initializeAllOptionValues } from '@/stores/helpers';
import { generateTaskPipelineOverride } from '@/utils/pipelineOverride';

const basePose: MinimapPose = {
  x: 128.5,
  y: 256.25,
  yaw_deg: 45,
  sigma_xy: 3.2,
  sigma_yaw: 5.0,
  confidence: 0.92,
  source: 'map_anchor',
};

describe('formatMinimapPoseDisplay', () => {
  it('formats full XYZ coordinates, tier badge, and diagnostic tooltip', () => {
    const res = formatMinimapPoseDisplay({
      ...basePose,
      z: 0.64,
      z_source: 'navmesh',
      world_xyz: [12.34, -4.52, 0.64],
      grid_cell: [42, 19],
      world_grid_xy: [108, -23],
      elevation_tier: 2,
      calibration_mode: 'axis_intersection',
    });

    expect(res).not.toBeNull();
    expect(res?.text).toBe('X 12.3  Y -4.5  Z 0.6');
    expect(res?.tierBadge).toBe('T2');
    expect(res?.tooltip).toContain('Grid: (42, 19)');
    expect(res?.tooltip).toContain('World grid: (108, -23)');
    expect(res?.tooltip).toContain('Tier: 2');
    expect(res?.tooltip).toContain('Z source: NavMesh');
    expect(res?.tooltip).toContain('Calibration: Two-line intersection');
  });

  it('handles null elevation, fallback pose.z, and avoids negative zero', () => {
    const noZ = formatMinimapPoseDisplay({
      ...basePose,
      world_xyz: [-0.02, 8.04, null],
      z: null,
      z_source: 'none',
    });
    expect(noZ?.text).toBe('X 0.0  Y 8.0  Z --');
    expect(noZ?.tierBadge).toBeNull();
    expect(noZ?.tooltip).toContain('Z source: Unknown');

    const fallbackZ = formatMinimapPoseDisplay({
      ...basePose,
      world_xyz: [3.2, -1.7, null],
      z: 1.26,
      z_source: 'inferred_tier',
      calibration_mode: 'custom_provider',
    });
    expect(fallbackZ?.text).toBe('X 3.2  Y -1.7  Z 1.3');
    expect(fallbackZ?.tooltip).toContain('Z source: Inferred tier');
    expect(fallbackZ?.tooltip).toContain('Calibration: custom_provider');
  });

  it('returns null for legacy snapshots without valid world_xyz', () => {
    expect(formatMinimapPoseDisplay(null)).toBeNull();
    expect(formatMinimapPoseDisplay(undefined)).toBeNull();
    expect(formatMinimapPoseDisplay(basePose)).toBeNull();
    expect(formatMinimapPoseDisplay({ ...basePose, world_xyz: null })).toBeNull();
    expect(
      formatMinimapPoseDisplay({ ...basePose, world_xyz: [Number.NaN, 1.0, 0.0] }),
    ).toBeNull();
  });
});

describe('PlayerPositionCalibration global_option override compatibility', () => {
  const pi: ProjectInterface = {
    interface_version: 2,
    name: 'MaaPetit',
    controller: [{ name: 'Win32', type: 'Win32' }],
    resource: [{ name: 'Default', path: ['./resource'] }],
    global_option: ['PlayerPositionCalibration'],
    option: {
      PlayerPositionCalibration: {
        type: 'select',
        default_case: 'ImageRecognition',
        cases: [
          {
            name: 'ImageRecognition',
            pipeline_override: {
              MaaPetit_PlayerPositionCalibration: {
                custom_action_param: { mode: 'image_recognition' },
              },
            },
          },
          {
            name: 'AxisIntersection',
            pipeline_override: {
              MaaPetit_PlayerPositionCalibration: {
                custom_action_param: { mode: 'axis_intersection' },
              },
            },
          },
        ],
      },
    },
    task: [{ name: 'minimap_goto', entry: 'MaaPetit_MinimapGoto' }],
  };

  const task: SelectedTask = {
    id: 't1',
    taskName: 'minimap_goto',
    enabled: true,
    expanded: false,
    optionValues: {},
  };

  it('initializes default ImageRecognition and emits selected AxisIntersection override', () => {
    const initialized = initializeAllOptionValues(pi.global_option ?? [], pi.option ?? {}, {});
    expect(initialized.PlayerPositionCalibration).toEqual({
      type: 'select',
      caseName: 'ImageRecognition',
    });

    const defaultOverride = JSON.parse(
      generateTaskPipelineOverride(task, pi, 'Win32', 'Default', initialized),
    ) as Array<Record<string, unknown>>;
    expect(defaultOverride).toContainEqual({
      MaaPetit_PlayerPositionCalibration: {
        custom_action_param: { mode: 'image_recognition' },
      },
    });

    const axisOverride = JSON.parse(
      generateTaskPipelineOverride(task, pi, 'Win32', 'Default', {
        PlayerPositionCalibration: { type: 'select', caseName: 'AxisIntersection' },
      }),
    ) as Array<Record<string, unknown>>;
    expect(axisOverride).toContainEqual({
      MaaPetit_PlayerPositionCalibration: {
        custom_action_param: { mode: 'axis_intersection' },
      },
    });
  });

  it('enables capture protection by default in overlay minimap settings', () => {
    expect(DEFAULT_MINIMAP_SETTINGS.windowMode).toBe('overlay');
    expect(DEFAULT_MINIMAP_SETTINGS.allowCapture).toBe(false);
  });
});

const labels = { idle: '空闲', noCache: '暂无岛屿地图缓存，请先运行自动化任务「岛屿地图初始化」' };

function snapshot(patch: Partial<MinimapSnapshot> = {}): MinimapSnapshot {
  return {
    schema_version: 1,
    updated_at_ms: 1,
    active: false,
    task_name: '',
    phase: 'idle',
    status_text: '',
    island_id: '',
    planet_name: '',
    pano_w: 0,
    pano_h: 0,
    tile_px: 0,
    pose: null,
    current_path: [],
    remaining_route_ids: [],
    current_target_id: null,
    progress: { done: 0, total: 0, plain_done: 0, fruit_done: 0, shaken: 0, skipped: 0 },
    trees: [],
    overrides_revision: 0,
    ...patch,
  };
}

describe('scan outcomes', () => {
  const base = { id: '42', stage: 'stitching', attempts: 0, cells: [], retry: null };

  it.each(['TerrainUnconfirmed', 'SnapshotChanged'])('explains visual-only publication for %s', (reason) => {
    const scan = { ...base, mode: 'visual', reason };
    const html = renderToStaticMarkup(createElement(ScanProgress, { snapshot: snapshot({ phase: 'ready', scan }) }));
    expect(html).toContain(i18n.t('islandMap.visual_ready'));
    expect(html).toContain(i18n.t('islandMap.' + reason));
    expect(html).not.toContain(i18n.t('minimap.buildFailed'));
  });

  it.each([['ScanTurnConflict', undefined], ['ScanTileConflict', 6]] as const)(
    'uses the disputed location instead of the last captured cell for %s', (reason, column) => {
      const scan = { ...base, reason, mode: 'pano', row: 3, column, cells: [[8, 9] as [number, number]] };
      const html = renderToStaticMarkup(createElement(ScanProgress, { snapshot: snapshot({ phase: 'failed', scan }) }));
      expect(html).toContain(i18n.t('islandMap.' + reason, { row: 3, next: 4, col: column }));
      expect(html).not.toContain('{{');
    });
});

describe('resolveMinimapStatus', () => {
  it('tells the user to run the automated task when no cache exists', () => {
    expect(resolveMinimapStatus(null, '', undefined, '', labels)).toBe(labels.noCache);
    expect(resolveMinimapStatus(snapshot({ phase: 'ready' }), '', undefined, '', labels)).toBe(labels.noCache);
  });

  it('falls back to the snapshot planet after an island was initialised', () => {
    const fresh = snapshot({ island_id: 'home_abc', planet_name: '禾夏', phase: 'ready' });
    // 悬浮窗在初始化前打开时，岛屿列表仍是空的，但快照已带出新岛名。
    expect(resolveMinimapStatus(fresh, '', undefined, '', labels)).toBe('禾夏 (空闲)');
    expect(resolveMinimapStatus(fresh, '', '梨子', '', labels)).toBe('梨子 (空闲)');
    // 初始化完成发布的摘要（如「梨子 (136)」）比通用「空闲」更有信息量。
    expect(resolveMinimapStatus({ ...fresh, status_text: '梨子 (136)' }, '', undefined, '', labels)).toBe('梨子 (136)');
  });

  it('shows the live task status while active and gives notices priority', () => {
    const active = snapshot({ active: true, phase: 'navigating', status_text: '前往 (12,34)', planet_name: '禾夏' });
    expect(resolveMinimapStatus(active, '', undefined, '', labels)).toBe('前往 (12,34)');
    expect(resolveMinimapStatus(active, '', undefined, '截图已保存', labels)).toBe('截图已保存');
    expect(resolveMinimapStatus(snapshot({ active: true, phase: 'navigating' }), '', undefined, '', labels)).toBe('navigating');
  });

  it('does not bleed island A status into island B preview', () => {
    const islandA = snapshot({
      island_id: 'home_a', planet_name: '禾夏', phase: 'ready', status_text: '禾夏 (136)',
    });
    // 用户切换到岛 B，但岛屿列表尚未刷新出 B 的元数据：宁可显示无缓存，也不借用 A 的摘要。
    expect(resolveMinimapStatus(islandA, 'home_b', undefined, '', labels)).toBe(labels.noCache);
    // 岛屿列表刷新后则显示当前选中岛的空闲态。
    expect(resolveMinimapStatus(islandA, 'home_b', '梨子', '', labels)).toBe('梨子 (空闲)');
    // 预览岛与快照同岛时仍可使用快照摘要。
    expect(resolveMinimapStatus(islandA, 'home_a', '禾夏', '', labels)).toBe('禾夏 (136)');
  });

  it('does not treat a planet name without an island id as a cached island', () => {
    expect(resolveMinimapStatus(snapshot({ planet_name: '禾夏' }), '', undefined, '', labels)).toBe(labels.noCache);
  });
});

it.each([[158, 80], [298, 220], [434, 335]])('fits an HD island in a %d × %d minimap and preserves edge clicks', (w, h) => {
  const vp = computeViewportTransform(w, h, 6400, 6700, 'overview', 2, basePose);
  for (const [x, y] of [[0, 0], [6400, 6700], [3200, 6600]]) {
    const [sx, sy] = worldToScreen(x, y, vp);
    expect(sx).toBeGreaterThanOrEqual(5);
    expect(sy).toBeGreaterThanOrEqual(5);
    expect(sx).toBeLessThanOrEqual(w - 5);
    expect(sy).toBeLessThanOrEqual(h - 5);
    const [wx, wy] = screenToWorld(sx, sy, vp);
    expect(wx).toBeCloseTo(x);
    expect(wy).toBeCloseTo(y);
  }
});

describe('MinimapOverlay interaction and canvas invalidation', () => {
  let dom: ReturnType<typeof makeWorkbenchDom>;
  let root: Root;
  let resize: () => void;
  let dprQuery: EventTarget;
  let clear: ReturnType<typeof vi.fn>;
  let loadSnapshot: () => Promise<MinimapSnapshot | null>;

  beforeEach(async () => {
    dom = makeWorkbenchDom();
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', Object.assign(dom.document.defaultView, {
      crypto: globalThis.crypto,
      setTimeout, clearTimeout,
      requestAnimationFrame: dom.scheduleFrame,
      cancelAnimationFrame: dom.cancelFrame,
      matchMedia: () => (dprQuery = new EventTarget()),
    }));
    vi.stubGlobal('ResizeObserver', class {
      constructor(private readonly notify: () => void) {}
      observe(target: unknown) {
        resize = () => {
          if (target === dom.document.body.elements('canvas')[0].parentNode) this.notify();
        };
      }
      disconnect() { resize = () => {}; }
    });
    mockWindows('minimap');
    loadSnapshot = async () => null;
    mockIPC((cmd, args) => {
      if (cmd === 'get_minimap_snapshot') return loadSnapshot();
      if (cmd === 'list_cached_islands') return [{
        island_id: 'home', planet_name: 'Home', map_revision: 'r1', has_scan: true, has_grid: true,
        tile_px: 16, pano_w: 800, pano_h: 400, tree_count: 0,
      }];
      if (cmd === 'preview_island_route') {
        const { start } = (args as { route: Itinerary }).route;
        return { goals: [{ x: 408, y: 200 }], start, meters: 5, seconds: 4 };
      }
      return null;
    }, { shouldMockEvents: true });
    const { createRoot } = await import('react-dom/client');
    const { MinimapOverlay } = await import('@/windows/MinimapOverlay');
    root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
    await act(async () => root.render(createElement(MinimapOverlay)));
    clear = vi.fn();
    const ctx = {
      clearRect: clear, save() {}, restore() {}, setTransform() {}, fillRect() {},
      beginPath() {}, arc() {}, fill() {}, fillText() {}, moveTo() {}, lineTo() {}, stroke() {},
    };
    const canvas = dom.document.body.elements('canvas')[0];
    Object.assign(canvas.parentNode!, { clientWidth: 300, clientHeight: 220 });
    Object.assign(canvas, { getContext: () => ctx });
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    clearMocks();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    expect(dom.pendingFrames()).toBe(0);
  });

  it('draws idle data once, animates while active and stops after the final snapshot', async () => {
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(1);
    expect(dom.pendingFrames()).toBe(0);
    await act(() => emit('minimap:state', snapshot({ active: true })));
    dom.flushFrames();
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(3);
    await act(() => emit('minimap:state', snapshot()));
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(4);
    expect(dom.pendingFrames()).toBe(0);
  });

  it('coalesces idle size changes and repaints at the new pixel ratio', async () => {
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(0);
    const canvas = dom.document.body.elements('canvas')[0];
    Object.assign(canvas.parentNode!, { clientWidth: 260, clientHeight: 200 });
    resize();
    resize();
    expect(dom.pendingFrames()).toBe(1);
    dom.flushFrames();
    expect(clear).toHaveBeenLastCalledWith(0, 0, 260, 200);
    Object.assign(window, { devicePixelRatio: 1.5 });
    dprQuery.dispatchEvent(new Event('change'));
    dom.flushFrames();
    expect(canvas).toMatchObject({ width: 390, height: 300 });
    Object.assign(window, { devicePixelRatio: 2 });
    await emit('tauri://scale-change', { scaleFactor: 2 });
    dom.flushFrames();
    expect(canvas).toMatchObject({ width: 520, height: 400 });
    expect(dom.pendingFrames()).toBe(0);
  });

  it('redraws a restored canvas without starting another animation loop', () => {
    dom.flushFrames();
    dom.document.body.elements('canvas')[0].dispatchEvent(new WorkbenchEvent('contextrestored'));
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(2);
    expect(dom.pendingFrames()).toBe(0);
  });

  it('never animates an old route on a different map revision', async () => {
    await act(() => emit('minimap:state', snapshot({ island_id: 'home', map_revision: 'old', active: true })));
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(0);
    await act(() => emit('minimap:state', snapshot({ island_id: 'home', map_revision: 'r1', active: true })));
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(1);
  });

  it('installs hints only while the window can receive input and names every tool', async () => {
    const dispose = vi.fn();
    const install = vi.spyOn(textTooltip, 'installTextTooltip').mockReturnValue(dispose);
    await act(() => emit('minimap:edit-mode', true));
    expect(install).toHaveBeenCalledTimes(1);
    const buttons = () => dom.document.body.elements('button');
    const modes = () => buttons().filter(button => button.getAttribute('aria-pressed') !== null);
    expect(modes().map(button => button.textContent)).toEqual([
      i18n.t('minimap.navigateLabel'), i18n.t('minimap.treeLabel'),
      i18n.t('minimap.includeLabel'), i18n.t('minimap.excludeLabel'),
    ]);
    for (const button of buttons()) {
      const hint = button.getAttribute('data-mp-tooltip');
      expect(hint === '' ? button.getAttribute('aria-label') : hint).toBeTruthy();
    }
    expect(modes()[1].getAttribute('aria-pressed')).toBe('true');
    await act(() => modes()[2].click());
    expect(modes().map(button => button.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'true', 'false']);
    expect(modes()[2].getAttribute('data-mp-tooltip')).toContain(i18n.t('minimap.toolIncludeRect'));
    await act(() => emit('minimap:edit-mode', false));
    expect(dispose).toHaveBeenCalledTimes(1);
    expect(buttons()).toHaveLength(0);

    await act(() => emit('minimap:config', { windowMode: 'windowed' }));
    expect(install).toHaveBeenCalledTimes(2);
    const capture = buttons().find(button => button.getAttribute('aria-label') === i18n.t('minimap.captureAlwaysAllowedWindowed'));
    expect(capture?.getAttribute('aria-disabled')).toBe('true');
    expect(capture?.getAttribute('data-mp-tooltip')).toBe('');
  });

  it('shows scan cells on the first build, then releases the overlay on interruption', async () => {
    const scan = { id: 'run', cells: [[0, 0], [0, 1], [1, 1]] as [number, number][],
      retry: [1, 0] as [number, number], attempts: 1 };
    await act(() => emit('minimap:state', snapshot({ task_name: 'island_map', island_id: '',
      active: true, phase: 'recapture', scan })));
    const contents = () => dom.document.body.textContent;
    expect(contents()).toContain(i18n.t('minimap.buildStages.recapture'));
    expect(contents()).toContain(i18n.t('minimap.buildPosition', { row: 2, col: 1 }));
    expect(contents()).toContain(i18n.t('minimap.buildTiles', { count: 3 }));
    expect(contents()).not.toContain(i18n.t('minimap.noCache'));
    expect(dom.document.body.elements('rect')).toHaveLength(4);
    expect(dom.pendingFrames()).toBe(0);
    await act(() => emit('minimap:state', snapshot({ task_name: 'island_map', island_id: '',
      active: true, phase: 'stitching', scan: { ...scan, retry: null } })));
    expect(contents()).toContain(i18n.t('minimap.buildStages.stitching'));
    await act(() => emit('minimap:state', snapshot({ task_name: 'island_map', active: false, phase: 'interrupted' })));
    expect(contents()).not.toContain(i18n.t('minimap.buildMap'));
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(0);
  });

  it.each([0, 1])('keeps live progress when the initial read returns %i ms behind', async (delta) => {
    let resolve!: (snap: MinimapSnapshot) => void;
    const pending = new Promise<MinimapSnapshot>((done) => { resolve = done; });
    loadSnapshot = vi.fn(() => pending);
    const { MinimapOverlay } = await import('@/windows/MinimapOverlay');
    await act(async () => root.render(createElement(MinimapOverlay, { key: 'new-task' })));
    expect(loadSnapshot).toHaveBeenCalled();
    const scan = { id: 'new', mode: 'flat', cells: [], retry: null, attempts: 0, stage: 'preflight' };
    const next = snapshot({ active: true, task_name: 'island_map', phase: 'preflight', scan });
    await act(() => emit('minimap:state', next));
    await act(async () => resolve(snapshot({ updated_at_ms: next.updated_at_ms - delta })));
    expect(dom.document.body.textContent).toContain(i18n.t('minimap.buildStages.preflight'));
  });

  it('distinguishes step measurement, homing and the first turn without counting probe frames', async () => {
    for (const [phase, count] of [['measuring', 0], ['reanchoring', 0], ['preflight', 6]] as const) {
      const cells = Array.from({ length: count }, (_, i): [number, number] => [-Math.floor(i / 3), i % 3]);
      const scan = { id: 'fast', mode: 'flat', cells, retry: null, attempts: 0, stage: phase };
      await act(() => emit('minimap:state', snapshot({ task_name: 'island_map', active: true, phase, scan })));
      expect(dom.document.body.textContent).toContain(i18n.t('minimap.buildStages.' + phase));
      expect(dom.document.body.textContent).toContain(i18n.t('minimap.buildTiles', { count }));
      expect(dom.pendingFrames()).toBe(0);
    }
  });

  it('shows the failing stage with the final scan time and clears it after the grace period', async () => {
    const scan = { id: 'last', mode: 'pano', cells: [[0, 0]] as [number, number][],
      attempts: 1, retry: null, stage: 'registration', elapsed_ms: 251540,
      show_result: true, reason: 'ScanAlignmentLost' };
    const end = snapshot({ task_name: 'island_map', active: false, phase: 'failed', scan });
    await act(() => emit('minimap:state', end));
    expect(dom.document.body.textContent).toContain('04:11');
    expect(dom.document.body.textContent).toContain(i18n.t('minimap.buildStages.registration'));
    expect(dom.document.body.textContent).toContain(i18n.t('islandMap.ScanAlignmentLost'));
    await act(() => emit('minimap:state', { ...end, scan: { ...scan, show_result: false } }));
    expect(dom.document.body.textContent).not.toContain(i18n.t('islandMap.ScanAlignmentLost'));
  });

  it('mirrors the privacy setting in the overlay toolbar', async () => {
    await act(() => emit('minimap:edit-mode', true));
    for (const allowCapture of [true, false]) {
      await act(() => emit('minimap:config', { allowCapture, windowMode: 'overlay' }));
      const hint = i18n.t(allowCapture ? 'minimap.captureAllowed' : 'minimap.captureProtected');
      expect(dom.document.body.elements('button').some((btn) => btn.getAttribute('aria-label') === hint)).toBe(true);
    }
  });

  it('updates the action hint when GPS visibility changes', async () => {
    await act(() => emit('minimap:config', { windowMode: 'windowed', showTrail: true }));
    const trail = dom.document.body.elements('button').find(
      button => button.getAttribute('aria-label') === i18n.t('minimap.hideGpsTrail'),
    )!;
    await act(() => trail.click());
    expect(trail.getAttribute('aria-label')).toBe(i18n.t('minimap.showGpsTrail'));
    await act(() => trail.click());
    expect(trail.getAttribute('aria-label')).toBe(i18n.t('minimap.hideGpsTrail'));
  });

  it('checks the landing offline, locates once on request and waits for a separate Start', async () => {
    await act(() => emit('minimap:config', { windowMode: 'windowed' }));
    await act(() => emit('minimap:state', snapshot({ island_id: 'home', map_revision: 'r1' })));
    dom.flushFrames();
    const byLabel = (key: string) => dom.document.body.elements('button')
      .find(button => button.getAttribute('aria-label') === i18n.t(key));
    const ipc = vi.spyOn(window.__TAURI_INTERNALS__, 'invoke');
    const commands = () => ipc.mock.calls.filter(([name]) => name === 'plugin:event|emit_to')
      .map(([, args]) => (args as { payload: RouteCommand }).payload);
    await act(() => byLabel('minimap.navigateLabel')!.click());
    const canvas = dom.document.body.elements('canvas')[0];
    Object.assign(canvas, { getBoundingClientRect: () => ({ left: 0, top: 0 }) });
    await act(async () => {
      canvas.dispatchEvent(Object.assign(new WorkbenchEvent('pointerdown'), { clientX: 150, clientY: 110 }));
    });
    expect(commands()).toEqual([]);
    expect(byLabel('islandMap.begin')).toBeUndefined();
    await act(() => byLabel('islandMap.locatePreview')!.click());
    const goal = { x: 408, y: 200 };
    expect(commands()).toMatchObject([{ action: 'locate', route: { start: null, goals: [goal] } }]);
    const status = {
      session_id: 'review', island_id: 'home', map_revision: 'r1', state: 'located', seq: 1,
      done: 0, skipped: 0, remaining: 0, overrides_revision: 0, observed_at_ms: Date.now(),
      player: { x: 90, y: 130 }, locate_only: true,
    };
    await act(() => emit('minimap:route-status', status));
    expect(ipc).toHaveBeenCalledWith('preview_island_route', expect.objectContaining({
      route: expect.objectContaining({ start: status.player }),
    }), undefined);
    expect(commands()).toHaveLength(1);
    await act(() => byLabel('islandMap.begin')!.click());
    expect(commands()).toMatchObject([{ action: 'locate' }, { action: 'start', route: { start: null, goals: [goal] } }]);
  });

  it('keeps a manually placed target pulsing before the task starts', async () => {
    await act(() => emit('minimap:config', { windowMode: 'windowed' }));
    await act(() => emit('minimap:state', snapshot({ island_id: 'home' })));
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(0);
    const navigate = dom.document.body.elements('button').find(
      (button) => button.getAttribute('aria-label') === i18n.t('minimap.navigateLabel'),
    );
    await act(() => navigate!.click());
    const canvas = dom.document.body.elements('canvas')[0];
    Object.assign(canvas, { getBoundingClientRect: () => ({ left: 0, top: 0 }) });
    await act(async () => {
      canvas.dispatchEvent(Object.assign(new WorkbenchEvent('pointerdown'), { clientX: 150, clientY: 110 }));
    });
    dom.flushFrames();
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(3);
    expect(dom.pendingFrames()).toBe(1);
    expect(dom.document.body.textContent).toContain(i18n.t('islandMap.locatePreview'));
    const buttons = () => dom.document.body.elements('button');
    const cancel = buttons().find(button => button.getAttribute('aria-label') === i18n.t('islandMap.cancel'));
    expect(cancel?.getAttribute('data-mp-tooltip')).toBe(i18n.t('minimap.cancelTarget'));
    await act(async () => {
      window.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }));
    });
    expect(dom.document.body.textContent).not.toContain(i18n.t('islandMap.locatePreview'));
    dom.flushFrames();
    expect(dom.pendingFrames()).toBe(0);

    await act(async () => {
      canvas.dispatchEvent(Object.assign(new WorkbenchEvent('pointerdown'), { clientX: 150, clientY: 110 }));
    });
    expect(dom.document.body.textContent).toContain(i18n.t('islandMap.locatePreview'));
    const trees = buttons().find(button => button.getAttribute('aria-label') === i18n.t('minimap.treeLabel'));
    await act(() => trees!.click());
    expect(dom.document.body.textContent).not.toContain(i18n.t('islandMap.locatePreview'));
  });

  it('resumes with the latest state when the hidden window reopens', async () => {
    const visible = (show: boolean) => {
      Object.assign(dom.document, { hidden: !show });
      dom.document.dispatchEvent(new WorkbenchEvent('visibilitychange'));
    };
    visible(false);
    await act(() => emit('minimap:state', snapshot({ active: true })));
    dom.flushFrames();
    expect(clear).not.toHaveBeenCalled();
    visible(true);
    dom.flushFrames();
    expect(clear).toHaveBeenCalledTimes(1);
    expect(dom.pendingFrames()).toBe(1);
    visible(false);
    expect(dom.pendingFrames()).toBe(0);
  });
});
