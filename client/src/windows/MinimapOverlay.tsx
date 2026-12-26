import { pointShifted, useIslandRoute, type RoutePreview } from '@/island/islandRoute';
import { useIslandAtlas } from '@/island/useIslandAtlas';
import { Slider } from '@/components/ui/Slider';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
/** Tauri v2 独立透明置顶悬浮小地图子窗口（运行态鼠标穿透 / 编辑态点选排除与矩形框选）。 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { emitTo, listen } from '@tauri-apps/api/event';
import { getCurrentWindow } from '@tauri-apps/api/window';
import { subscribeDevicePixelRatioChange } from '@/utils/overlaySizing';
import { AppWindow, Camera, Compass, Eraser, Eye, Layers, Lock, Map as MapIcon, Maximize2, MousePointerClick, Navigation, Route, Shield, SquareDashed, SquareX, Trash2, X } from 'lucide-react';
import { pickTreeAtScreen, renderMinimapCanvas, screenToWorld } from '@/island/minimapCanvas';
import { formatMinimapPoseDisplay } from './minimapPoseFormat';
import { resolveMinimapStatus } from './minimapStatus';
import {
  DEFAULT_MINIMAP_SETTINGS,
  EMPTY_OVERRIDES,
  type IslandSummary,
  type MinimapBaseLayer,
  type MinimapEditTool,
  type MinimapOverridesPatch,
  type MinimapPose,
  type MinimapSettings,
  type MinimapSnapshot,
  type MinimapTreeItem,
  type MinimapViewMode,
  type MinimapWindowMode,
  type RectTuple,
  type ViewportTransform,
} from '@/island/minimapTypes';

const PREFS_STORAGE_KEY = 'maapetit:minimap_prefs';
type SyncedMinimapConfig = Partial<MinimapSettings> & { language?: string | null; previewIsland?: string; editing?: boolean };
const NO_TREES: MinimapTreeItem[] = [];

function loadStoredPrefs(): Partial<MinimapSettings> {
  try {
    const raw = window.localStorage.getItem(PREFS_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Partial<MinimapSettings>) : {};
  } catch {
    return {};
  }
}

function saveStoredPrefs(patch: Partial<MinimapSettings>): void {
  try {
    const merged = { ...loadStoredPrefs(), ...patch };
    window.localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(merged));
  } catch {
    // 忽略沙盒存储写入失败。
  }
}

function lerpAngleDeg(cur: number, target: number, alpha: number): number {
  const diff = ((((target - cur) % 360) + 540) % 360) - 180;
  return (cur + diff * alpha + 360) % 360;
}

export const MinimapOverlay: React.FC = () => {
  const { t, i18n } = useTranslation();
  const stored = useMemo(() => loadStoredPrefs(), []);

  const [editMode, setEditMode] = useState(false);
  const [tool, setTool] = useState<MinimapEditTool>('toggle');
  const [opacity, setOpacity] = useState<number>(stored.opacity ?? DEFAULT_MINIMAP_SETTINGS.opacity);
  const [viewMode, setViewMode] = useState<MinimapViewMode>(stored.viewMode ?? DEFAULT_MINIMAP_SETTINGS.viewMode);
  const [zoom, setZoom] = useState<number>(stored.zoom ?? DEFAULT_MINIMAP_SETTINGS.zoom);
  const [windowMode, setWindowMode] = useState<MinimapWindowMode>(stored.windowMode ?? DEFAULT_MINIMAP_SETTINGS.windowMode);
  const [allowCapture, setAllowCapture] = useState<boolean>(stored.allowCapture ?? DEFAULT_MINIMAP_SETTINGS.allowCapture);
  const [baseLayer, setBaseLayer] = useState<MinimapBaseLayer>(stored.baseLayer ?? DEFAULT_MINIMAP_SETTINGS.baseLayer ?? 'scan');
  const [showTrail, setShowTrail] = useState<boolean>(stored.showTrail ?? DEFAULT_MINIMAP_SETTINGS.showTrail ?? true);
  const [layerFilter, setLayerFilter] = useState<number | null>(null);
  const [trailClearBaseline, setTrailClearBaseline] = useState<{ runId: string; trailLen: number; fixSeq: number } | null>(null);
  const [captureNotice, setCaptureNotice] = useState<string>('');
  const noticeTimerRef = useRef<number | null>(null);

  const [received, setSnapshot] = useState<MinimapSnapshot | null>(null);
  const [islands, setIslands] = useState<IslandSummary[]>([]);
  const [previewIslandId, setPreviewIslandId] = useState<string>('');
  const [draftRect, setDraftRect] = useState<{ kind: 'include' | 'exclude'; rect: RectTuple } | null>(null);
  const [review, setReview] = useState<{ plan: RoutePreview; simulated: boolean }>();
  const landing = review?.plan.goals[0];
  const [checking, setChecking] = useState(false);
  const [pendingTarget, setPendingTarget] = useState<[number, number] | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const requestDrawRef = useRef<(() => void) | null>(null);
  const vpRef = useRef<ViewportTransform>({ scale: 1, offsetX: 0, offsetY: 0, worldW: 1, worldH: 1 });
  const planRevealStartRef = useRef<number>(0);
  const lastPathSigRef = useRef<string>('');
  const [panoReloadTick, setPanoReloadTick] = useState(0);
  const lastSnapIslandRef = useRef<string>('');
  const lastReadyStatusKeyRef = useRef<string>('');
  const islandListReqRef = useRef(0);
  const smoothPoseRef = useRef<MinimapPose | null>(null);
  const dragStartRef = useRef<[number, number] | null>(null);

  const activeIslandId = useMemo(() => {
    if (received?.active && received.island_id) return received.island_id;
    return previewIslandId || received?.island_id || islands[0]?.island_id || '';
  }, [received, previewIslandId, islands]);

  const i18nRef = useRef(i18n);
  i18nRef.current = i18n;

  const activeIslandMeta = useMemo(
    () => islands.find((it) => it.island_id === activeIslandId) ?? null,
    [islands, activeIslandId],
  );

  // Keep pre-versioned task snapshots compatible. Never draw another
  // island's position, path or trees on a newly rebuilt or previewed map.
  const snapshot = received && (!received.island_id || received.island_id === activeIslandId)
    && (!received.map_revision || received.map_revision === activeIslandMeta?.map_revision) ? received : null;
  const { atlas, saveEdits, error: atlasError } = useIslandAtlas(activeIslandMeta, snapshot, false, panoReloadTick);
  const previewTrees = atlas?.trees ?? NO_TREES;
  const overrides = atlas?.overrides ?? EMPTY_OVERRIDES;
  const panoImg = atlas?.scan ?? null;
  const cacheImg = atlas?.cache ?? null;
  const trees = useMemo<MinimapTreeItem[]>(() => {
    if (snapshot?.active && snapshot.island_id === activeIslandId && snapshot.trees.length > 0) {
      return snapshot.trees;
    }
    if (previewTrees.length > 0) return previewTrees;
    if (snapshot?.island_id === activeIslandId) return snapshot.trees;
    return [];
  }, [snapshot, activeIslandId, previewTrees]);

  const syncPrefsToMain = useCallback((patch: Partial<MinimapSettings>) => {
    saveStoredPrefs(patch);
    // 先写 Rust 权威态（broadcast=false 防回流乒乓），再通知主窗持久化到 AppConfig。
    void invoke('sync_minimap_settings', { settings: patch, broadcast: false }).catch(() => {});
    void emitTo('main', 'minimap:prefs-changed', patch).catch(() => {});
  }, []);

  // 仅挂载一次：拉取快照、编辑态、缓存岛屿与 Rust 同步的偏好/语言，并对异步 listen 做 StrictMode 卸载防泄漏。
  useEffect(() => {
    let alive = true;
    const unlisteners: Array<() => void> = [];

    const applyConfig = (cfg: SyncedMinimapConfig | null | undefined) => {
      if (!cfg) return;
      if (typeof cfg.opacity === 'number' && Number.isFinite(cfg.opacity)) {
        const nextOp = cfg.opacity;
        setOpacity((prev) => (Math.abs(prev - nextOp) > 1e-4 ? nextOp : prev));
      }
      if (cfg.viewMode === 'follow' || cfg.viewMode === 'overview') {
        const nextVm = cfg.viewMode;
        setViewMode((prev) => (prev !== nextVm ? nextVm : prev));
      }
      if (typeof cfg.zoom === 'number' && Number.isFinite(cfg.zoom)) {
        const nextZoom = cfg.zoom;
        setZoom((prev) => (Math.abs(prev - nextZoom) > 1e-4 ? nextZoom : prev));
      }
      if (cfg.windowMode === 'overlay' || cfg.windowMode === 'windowed') {
        const nextWm = cfg.windowMode;
        setWindowMode((prev) => (prev !== nextWm ? nextWm : prev));
      }
      if (typeof cfg.allowCapture === 'boolean') {
        const nextAc = cfg.allowCapture;
        setAllowCapture((prev) => (prev !== nextAc ? nextAc : prev));
      }
      if (cfg.baseLayer === 'scan' || cfg.baseLayer === 'cache') {
        const nextBl = cfg.baseLayer;
        setBaseLayer((prev) => (prev !== nextBl ? nextBl : prev));
      }
      if (typeof cfg.showTrail === 'boolean') {
        const nextSt = cfg.showTrail;
        setShowTrail((prev) => (prev !== nextSt ? nextSt : prev));
      }
      const lang = typeof cfg.language === 'string' ? cfg.language.trim() : '';
      if (lang && i18nRef.current.resolvedLanguage !== lang && i18nRef.current.language !== lang) {
        void i18nRef.current.changeLanguage(lang);
      }
    };

    const register = async (pending: Promise<() => void>) => {
      const unsub = await pending;
      if (alive) unlisteners.push(unsub);
      else unsub();
    };

    const refreshIslands = () => {
      const req = ++islandListReqRef.current;
      void invoke<IslandSummary[]>('list_cached_islands')
        .then((list) => {
          if (alive && req === islandListReqRef.current) setIslands(list);
        })
        .catch(() => {});
    };

    const bootstrap = async () => {
      try {
        const [snap, list, synced] = await Promise.all([
          invoke<MinimapSnapshot | null>('get_minimap_snapshot'),
          invoke<IslandSummary[]>('list_cached_islands'),
          invoke<SyncedMinimapConfig>('get_minimap_settings'),
        ]);
        if (!alive) return;
        applyConfig(synced);
        if (snap && (!snap.active || Math.abs(Date.now() - snap.updated_at_ms) < 5000)) setSnapshot(snap);
        lastSnapIslandRef.current = snap ? JSON.stringify([snap.island_id, snap.map_revision]) : '';
        if (snap?.phase === 'ready') {
          lastReadyStatusKeyRef.current = `${snap.island_id}:${snap.updated_at_ms}`;
        }
        setEditMode(Boolean(synced?.editing));
        setIslands(list);
        const preferred = synced?.previewIsland;
        if (preferred && list.some((i) => i.island_id === preferred)) {
          setPreviewIslandId(preferred);
        } else if (!snap?.island_id && list.length > 0) {
          setPreviewIslandId(list[0].island_id);
        }
      } catch {
        // 允许空缓存态静默启动。
      }
      if (!alive) return;

      await Promise.all([
        register(
          listen<MinimapSnapshot>('minimap:state', (ev) => {
            if (!alive || !ev.payload) return;
            const next = ev.payload;
            setSnapshot(next);
            // 初始化/更新任务在悬浮窗打开之后才落盘缓存：快照就绪或岛屿变化时补拉岛屿列表，
            // 否则状态栏会一直停留在「无缓存，请先运行自动化任务」。
            // ready 状态每 100ms 都会随快照重发，必须按 updated_at_ms 取边沿；并发请求用序号丢弃过期响应。
            const identity = JSON.stringify([next.island_id, next.map_revision]);
            const islandChanged = identity !== lastSnapIslandRef.current;
            const readyKey = next.phase === 'ready' ? `${next.island_id}:${next.updated_at_ms}` : '';
            const readyEdge = Boolean(readyKey) && readyKey !== lastReadyStatusKeyRef.current;
            if (readyEdge || islandChanged) {
              lastSnapIslandRef.current = identity;
              if (readyEdge) {
                lastReadyStatusKeyRef.current = readyKey;
                setPanoReloadTick((v) => v + 1);
              }
              refreshIslands();
            }
          }),
        ),
        register(
          listen<boolean>('minimap:edit-mode', (ev) => {
            if (!alive) return;
            const next = Boolean(ev.payload);
            setEditMode(next);
            if (next) refreshIslands();
          }),
        ),
        register(listen<string>('minimap:preview', ({ payload }) => {
          if (alive) {
            setPreviewIslandId(payload);
            refreshIslands();
          }
        })),
        register(
          listen<SyncedMinimapConfig>('minimap:config', (ev) => {
            if (alive) applyConfig(ev.payload);
          }),
        ),
      ]);
    };

    void bootstrap();
    return () => {
      alive = false;
      for (const fn of unlisteners) fn();
    };
  }, []);

  // 窗口移动与缩放防抖持久化至主配置（含 StrictMode 异步解绑守卫）。
  useEffect(() => {
    const win = getCurrentWindow();
    let alive = true;
    let timer: number | null = null;
    const unsubs: Array<() => void> = [];

    const scheduleSave = () => {
      if (!alive) return;
      if (timer !== null) window.clearTimeout(timer);
      timer = window.setTimeout(async () => {
        if (!alive) return;
        try {
          const [pos, size, sf] = await Promise.all([win.outerPosition(), win.innerSize(), win.scaleFactor()]);
          if (!alive) return;
          const scale = Math.max(0.5, sf);
          syncPrefsToMain({
            x: Math.round(pos.x / scale),
            y: Math.round(pos.y / scale),
            width: Math.round(size.width / scale),
            height: Math.round(size.height / scale),
          });
        } catch {
          // 忽略隐藏态几何读取错误。
        }
      }, 300);
    };

    void Promise.all([
      win.onMoved(scheduleSave),
      win.onResized(scheduleSave),
      win.onScaleChanged(() => requestDrawRef.current?.()),
    ]).then((listeners) => {
      if (alive) unsubs.push(...listeners);
      else listeners.forEach((unsubscribe) => unsubscribe());
    });
    return () => {
      alive = false;
      if (timer !== null) window.clearTimeout(timer);
      for (const u of unsubs) u();
    };
  }, [syncPrefsToMain]);

  useEffect(() => {
    smoothPoseRef.current = null;
    setLayerFilter(null);
    setDraftRect(null);
    dragStartRef.current = null;
  }, [activeIslandId, activeIslandMeta?.map_revision]);

  // 切到单层或可用层不包含当前 layerFilter 时自动复位到全层。
  const rawGpsForLayer = snapshot?.gps && (!snapshot.island_id || snapshot.island_id === activeIslandId)
    ? snapshot.gps
    : null;
  const availableLayersKey = (rawGpsForLayer?.available_layers ?? []).join(',');
  useEffect(() => {
    if (layerFilter === null) return;
    const layers = rawGpsForLayer?.available_layers ?? [];
    if (layers.length <= 1 || !layers.includes(layerFilter)) {
      setLayerFilter(null);
    }
  }, [layerFilter, availableLayersKey, rawGpsForLayer]);

  // 空闲预览只在数据或尺寸变化时绘制；任务中的位姿插值和点选目标的脉冲仍需逐帧刷新。
  useEffect(() => {
    let rafId: number | null = null;
    const cancel = () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      rafId = null;
    };
    const requestDraw = () => {
      if (document.hidden) return cancel();
      if (rafId === null) rafId = window.requestAnimationFrame(draw);
    };
    const draw = (ts: number) => {
      rafId = null;
      const canvas = canvasRef.current;
      const box = containerRef.current;
      if (canvas && box) {
        const cssW = Math.max(80, box.clientWidth);
        const cssH = Math.max(80, box.clientHeight);
        const dpr = Math.max(1, window.devicePixelRatio || 1);
        const pw = Math.round(cssW * dpr);
        const ph = Math.round(cssH * dpr);
        if (canvas.width !== pw || canvas.height !== ph) {
          canvas.width = pw;
          canvas.height = ph;
        }
        const targetPose = snapshot?.pose ?? null;
        if (!targetPose) {
          smoothPoseRef.current = null;
        } else if (!smoothPoseRef.current) {
          smoothPoseRef.current = { ...targetPose };
        } else {
          const cur = smoothPoseRef.current;
          const jumpDist = Math.hypot(targetPose.x - cur.x, targetPose.y - cur.y);
          // 硬锚点大幅纠偏 (>40px) 时直接跳转避免拖尾错觉。
          const alpha = jumpDist > 40 ? 1.0 : 0.28;
          smoothPoseRef.current = {
            ...targetPose,
            x: cur.x + (targetPose.x - cur.x) * alpha,
            y: cur.y + (targetPose.y - cur.y) * alpha,
            yaw_deg: lerpAngleDeg(cur.yaw_deg, targetPose.yaw_deg, alpha),
          };
        }

        const hasSnapDims = Boolean(snapshot?.island_id === activeIslandId && snapshot.pano_w > 0 && snapshot.pano_h > 0);
        const dimMismatch = Boolean(
          panoImg && hasSnapDims && snapshot && panoImg.naturalHeight > 0 && snapshot.pano_h > 0
          && Math.abs(panoImg.naturalWidth / panoImg.naturalHeight - snapshot.pano_w / snapshot.pano_h) > 0.03,
        );
        // 仅宽高比不匹配的旧图重载途中隐藏；pano_preview.jpg 为等比缩略图，绘制到完整逻辑世界尺寸 [worldW, worldH]。
        const drawImg = dimMismatch ? null : panoImg;
        const worldW = (hasSnapDims ? snapshot!.pano_w : 0) || activeIslandMeta?.pano_w || drawImg?.naturalWidth || cacheImg?.naturalWidth || 800;
        const worldH = (hasSnapDims ? snapshot!.pano_h : 0) || activeIslandMeta?.pano_h || drawImg?.naturalHeight || cacheImg?.naturalHeight || 400;
        const rawGps = snapshot?.gps && (!snapshot.island_id || snapshot.island_id === activeIslandId)
          ? snapshot.gps
          : null;
        const keepRehearsePath = Boolean(!snapshot?.active && rawGps?.mode === 'rehearse' && (snapshot?.current_path?.length ?? 0) >= 2);
        const liveTarget: [number, number] | null =
          ((snapshot?.active || keepRehearsePath) && snapshot?.target_xy && snapshot.target_xy.length >= 2)
            ? [snapshot.target_xy[0], snapshot.target_xy[1]]
            : pendingTarget;
        const activePath = review?.plan.path ?? ((snapshot?.active || keepRehearsePath) ? (snapshot?.current_path ?? []) : []);
        const pathSig = activePath.length >= 2
          ? `${activePath.length}:${Math.round(activePath[0].x)}:${Math.round(activePath[0].y)}:${Math.round(activePath[activePath.length - 1].x)}:${Math.round(activePath[activePath.length - 1].y)}`
          : '';
        if (pathSig && pathSig !== lastPathSigRef.current) {
          lastPathSigRef.current = pathSig;
          planRevealStartRef.current = ts;
        } else if (!pathSig) {
          lastPathSigRef.current = '';
        }
        const planRevealT = pathSig ? Math.min(1, (ts - planRevealStartRef.current) / 480) : 1;
        const sameIslandGps = rawGps && trailClearBaseline && rawGps.run_id === trailClearBaseline.runId
          ? {
            ...rawGps,
            predicted_trail: (rawGps.predicted_trail ?? []).slice(trailClearBaseline.trailLen),
            observed_fixes: (rawGps.observed_fixes ?? []).filter((fx) => fx.seq > trailClearBaseline.fixSeq),
          }
          : rawGps;
        const ctx = canvas.getContext('2d');
        if (ctx) {
          vpRef.current = renderMinimapCanvas({
            ctx, cssW, cssH, dpr, panoImg: drawImg, cacheImg, baseLayer, worldW, worldH,
            tilePx: (hasSnapDims ? snapshot!.tile_px : 0) || activeIslandMeta?.tile_px || 16,
            viewMode, zoom,
            displayPose: snapshot?.active ? smoothPoseRef.current : null,
            trees, overrides,
            currentPath: activePath,
            remainingRouteIds: snapshot?.active ? snapshot.remaining_route_ids : [],
            currentTargetId: snapshot?.active ? snapshot.current_target_id : null,
            targetPoint: landing ? [landing.x, landing.y] : liveTarget,
            draftRect,
            pulsePhase: ts * 0.006,
            gps: sameIslandGps,
            showTrail,
            layerFilter,
            planRevealT,
          });
        }
      }
      if (snapshot?.active || pendingTarget || (lastPathSigRef.current && ts - planRevealStartRef.current < 500)) {
        requestDraw();
      }
    };
    requestDrawRef.current = requestDraw;
    requestDraw();
    return () => {
      requestDrawRef.current = null;
      cancel();
    };
  }, [panoImg, cacheImg, baseLayer, showTrail, layerFilter, trailClearBaseline, snapshot, activeIslandId, activeIslandMeta, viewMode, zoom, trees, overrides, draftRect, pendingTarget, review, landing]);

  // 工具栏显隐也会改变画布的可用高度；避免在每次任务快照到达时重绑监听。
  useEffect(() => {
    const box = containerRef.current;
    const canvas = canvasRef.current;
    if (!box || !canvas) return;
    const redraw = () => requestDrawRef.current?.();
    const observer = new ResizeObserver(redraw);
    observer.observe(box);
    const unsubscribeDpr = subscribeDevicePixelRatioChange(
      () => window.devicePixelRatio,
      typeof window.matchMedia === 'function' ? (query) => window.matchMedia(query) : undefined,
      redraw,
    );
    canvas.addEventListener('contextrestored', redraw);
    window.addEventListener('resize', redraw);
    document.addEventListener('visibilitychange', redraw);
    return () => {
      observer.disconnect();
      unsubscribeDpr();
      canvas.removeEventListener('contextrestored', redraw);
      window.removeEventListener('resize', redraw);
      document.removeEventListener('visibilitychange', redraw);
    };
  }, []);

  useEffect(() => () => {
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
  }, []);

  const isWindowed = windowMode === 'windowed';
  const interactive = editMode || isWindowed;
  const route = useIslandRoute(activeIslandMeta, overrides.revision);
  const { status: routeStatus, active: navigating, changing: canReplace } = route;
  const requestNo = useRef(0);
  useEffect(() => {
    requestNo.current++;
    setChecking(false);
    setPendingTarget(null);
    setReview(undefined);
  }, [activeIslandId, activeIslandMeta?.map_revision, overrides.revision]);

  const applyOverridesPatch = async (patch: MinimapOverridesPatch) => {
    try {
      await saveEdits(patch);
    } catch (err) {
      showNotice(String(err));
      setPanoReloadTick((n) => n + 1);
    }
  };

  const showNotice = useCallback((msg: string) => {
    setCaptureNotice(msg);
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = window.setTimeout(() => setCaptureNotice(''), 3000);
  }, []);

  const handleToggleWindowMode = async () => {
    const next: MinimapWindowMode = isWindowed ? 'overlay' : 'windowed';
    try {
      const applied = await invoke<MinimapWindowMode>('set_minimap_window_mode', { windowMode: next });
      setWindowMode(applied);
      saveStoredPrefs({ windowMode: applied });
    } catch {
      // 切换失败保持现状。
    }
  };

  const handleToggleAllowCapture = async () => {
    if (isWindowed) return;
    const next = !allowCapture;
    try {
      const applied = await invoke<boolean>('set_minimap_allow_capture', { allowCapture: next });
      setAllowCapture(applied);
      saveStoredPrefs({ allowCapture: applied });
    } catch {
      // 切换失败保持现状。
    }
  };

  const handleSaveScreenshot = async () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      const dataUrl = canvas.toDataURL('image/png');
      const savedPath = await invoke<string>('save_minimap_screenshot', { dataUrl });
      const fileName = savedPath.split(/[\\/]/).pop() || savedPath;
      showNotice(`${t('minimap.screenshotSaved')}: ${fileName}`);
    } catch {
      showNotice(t('minimap.screenshotFailed'));
    }
  };

  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!interactive || e.button !== 0 || !activeIslandId) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    if (tool === 'navigate') {
      const [rawWx, rawWy] = screenToWorld(sx, sy, vpRef.current);
      if (!atlas || !activeIslandMeta || rawWx < 0 || rawWy < 0 || rawWx >= activeIslandMeta.pano_w || rawWy >= activeIslandMeta.pano_h) return;
      if (!activeIslandMeta.has_scan) { showNotice(t('islandMap.ScanRequired')); return; }
      if (navigating && !canReplace) { showNotice(t('islandMap.busy')); return; }
      const request = ++requestNo.current;
      setPendingTarget([rawWx, rawWy]);
      setReview(undefined);
      setChecking(true);
      const chosen = [{ x: rawWx, y: rawWy }];
      const player = snapshot?.active && snapshot.island_id === activeIslandId &&
        snapshot.map_revision === activeIslandMeta.map_revision && snapshot.gps?.mode !== 'rehearse'
        && snapshot.pose?.confidence && Math.abs(Date.now() - snapshot.updated_at_ms) < 5000 ? snapshot.pose : null;
      const origin = player ?? { x: activeIslandMeta.pano_w / 2, y: activeIslandMeta.pano_h / 2 };
      void route.preview(chosen, origin).catch((err) => {
        if (request !== requestNo.current || player || !['NoPath', 'UnsupportedStart', 'goal_unreachable'].includes(String(err))) throw err;
        // A synthetic origin can lie in water or on a separate island.
        return route.preview(chosen);
      }).then((plan) => {
        if (request === requestNo.current) setReview({ plan, simulated: !player });
      }).catch((err) => {
        if (request !== requestNo.current) return;
        setPendingTarget(null);
        showNotice(t('islandMap.' + String(err), String(err)));
      }).finally(() => { if (request === requestNo.current) setChecking(false); });
      return;
    }

    if (tool === 'toggle') {
      const hit = pickTreeAtScreen(sx, sy, trees, vpRef.current, 12);
      if (!hit) return;
      if (overrides.runtime_false_positives.includes(hit.id)) {
        void applyOverridesPatch({ restore_ids: [hit.id] });
        return;
      }
      const nextExc = new Set(overrides.excluded_ids);
      if (nextExc.has(hit.id)) nextExc.delete(hit.id);
      else nextExc.add(hit.id);
      void applyOverridesPatch({ excluded_ids: Array.from(nextExc) });
      return;
    }

    e.currentTarget.setPointerCapture(e.pointerId);
    const [wx, wy] = screenToWorld(sx, sy, vpRef.current);
    dragStartRef.current = [wx, wy];
    setDraftRect({ kind: tool === 'include_rect' ? 'include' : 'exclude', rect: [wx, wy, 0, 0] });
  };

  const handleCanvasPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!dragStartRef.current || !draftRect) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const [wx, wy] = screenToWorld(e.clientX - rect.left, e.clientY - rect.top, vpRef.current);
    const [x0, y0] = dragStartRef.current;
    setDraftRect({
      kind: draftRect.kind,
      rect: [Math.min(x0, wx), Math.min(y0, wy), Math.abs(wx - x0), Math.abs(wy - y0)],
    });
  };

  const handleCanvasPointerUp = () => {
    if (!dragStartRef.current || !draftRect) return;
    const finished = draftRect;
    dragStartRef.current = null;
    setDraftRect(null);
    if (finished.rect[2] < 8 || finished.rect[3] < 8) return;
    if (finished.kind === 'include') {
      void applyOverridesPatch({ include_rects: [...overrides.include_rects, finished.rect] });
    } else {
      void applyOverridesPatch({ exclude_rects: [...overrides.exclude_rects, finished.rect] });
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    if (!interactive || viewMode !== 'follow') return;
    const next = Math.max(0.75, Math.min(3.0, Number((zoom + (e.deltaY < 0 ? 0.15 : -0.15)).toFixed(2))));
    setZoom(next);
    syncPrefsToMain({ zoom: next });
  };

  const toggleViewMode = () => {
    const next: MinimapViewMode = viewMode === 'follow' ? 'overview' : 'follow';
    setViewMode(next);
    syncPrefsToMain({ viewMode: next });
  };

  const toggleBaseLayer = () => {
    const next: MinimapBaseLayer = baseLayer === 'scan' ? 'cache' : 'scan';
    setBaseLayer(next);
    syncPrefsToMain({ baseLayer: next });
  };

  const toggleShowTrail = () => {
    const next = !showTrail;
    setShowTrail(next);
    syncPrefsToMain({ showTrail: next });
  };

  const handleClearTrail = async () => {
    const gps = snapshot?.gps && (!snapshot.island_id || snapshot.island_id === activeIslandId)
      ? snapshot.gps
      : null;
    if (gps) {
      const fixes = gps.observed_fixes ?? [];
      setTrailClearBaseline({
        runId: gps.run_id,
        trailLen: (gps.predicted_trail ?? []).length,
        fixSeq: fixes.length > 0 ? fixes[fixes.length - 1].seq : 0,
      });
    }
    try {
      if (!snapshot?.active) {
        await invoke('clear_minimap_trail');
      }
      showNotice(t('minimap.trailCleared'));
    } catch {
      // 忽略空快照清空异常。
    }
  };

  const activeGps = snapshot?.gps && (!snapshot.island_id || snapshot.island_id === activeIslandId)
    ? snapshot.gps
    : null;
  const availableLayers = activeGps?.available_layers ?? [];

  const done = snapshot?.progress?.done ?? 0;
  const total = snapshot?.active ? (snapshot.progress?.total ?? trees.length) : trees.length;
  const statusLabel = resolveMinimapStatus(
    snapshot,
    activeIslandId,
    activeIslandMeta?.planet_name,
    captureNotice || atlasError,
    { idle: t('minimap.idle'), noCache: t('minimap.noCache') },
  );
  // 仅展示与当前视图同岛（或快照未标注岛屿）的三维坐标，避免编辑态切换预览岛时错显旧岛坐标。
  const visiblePose =
    snapshot?.pose && (!snapshot.island_id || snapshot.island_id === activeIslandId)
      ? snapshot.pose
      : null;
  const poseDisplay = useMemo(
    () =>
      formatMinimapPoseDisplay(visiblePose, {
        grid: t('minimap.coordGrid'),
        worldGrid: t('minimap.coordWorldGrid'),
        tier: t('minimap.coordTier'),
        zSource: t('minimap.coordZSource'),
        calibrationMode: t('minimap.coordCalibrationMode'),
        modeImageRecognition: t('minimap.modeImageRecognition'),
        modeAxisIntersection: t('minimap.modeAxisIntersection'),
        zSourceNavmesh: t('minimap.zSourceNavmesh'),
        zSourceInferredTier: t('minimap.zSourceInferredTier'),
        zSourceNone: t('minimap.zSourceNone'),
      }),
    [visiblePose, t],
  );

  return (
    <div
      className={`w-full h-full flex flex-col overflow-hidden select-none text-slate-100 ${isWindowed ? 'rounded-none' : 'rounded-xl'}`}
      style={{
        opacity: isWindowed ? 1.0 : Math.max(0.3, Math.min(1.0, opacity)),
        backgroundColor: isWindowed ? 'rgba(15, 23, 42, 0.96)' : (editMode ? 'rgba(15, 23, 42, 0.86)' : 'rgba(15, 23, 42, 0.62)'),
        backdropFilter: isWindowed ? undefined : 'blur(6px)',
        border: isWindowed
          ? '1px solid rgba(148, 163, 184, 0.35)'
          : (editMode ? '2px dashed rgba(250, 204, 21, 0.95)' : '1px solid rgba(255, 255, 255, 0.22)'),
      }}
    >
      {interactive && (
        <div
          data-tauri-drag-region
          className={`flex flex-wrap items-center gap-1 px-1.5 py-1 bg-slate-900/95 text-[11px] shrink-0 ${
            isWindowed ? 'border-b border-slate-700/80' : 'border-b border-amber-400/40'
          }`}
        >
          {!isWindowed && (
            <button
              onClick={() => void invoke('set_minimap_edit_mode', { editing: false })}
              className="flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-500 text-slate-950 font-semibold hover:bg-amber-400"
              data-mp-tooltip={t('minimap.lockDone')}
            >
              <Lock className="w-3 h-3" />
              <span>{t('minimap.lockDone')}</span>
            </button>
          )}
          <button
            onClick={toggleViewMode}
            className="p-1 rounded bg-slate-800 hover:bg-slate-700"
            data-mp-tooltip="" aria-label={viewMode === 'follow' ? t('minimap.viewOverview') : t('minimap.viewFollow')}
          >
            {viewMode === 'follow' ? <Maximize2 className="w-3 h-3" /> : <Compass className="w-3 h-3" />}
          </button>
          <button
            onClick={() => setTool('navigate')}
            className={`p-1 rounded ${tool === 'navigate' ? 'bg-cyan-400 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={t('minimap.toolNavigate')}
          >
            <Navigation className="w-3 h-3" />
          </button>
          <button
            onClick={() => setTool('toggle')}
            className={`p-1 rounded ${tool === 'toggle' ? 'bg-sky-500 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={t('minimap.toolToggle')}
          >
            <MousePointerClick className="w-3 h-3" />
          </button>
          <button
            onClick={() => setTool('include_rect')}
            className={`p-1 rounded ${tool === 'include_rect' ? 'bg-emerald-500 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={t('minimap.toolIncludeRect')}
          >
            <SquareDashed className="w-3 h-3" />
          </button>
          <button
            onClick={() => setTool('exclude_rect')}
            className={`p-1 rounded ${tool === 'exclude_rect' ? 'bg-rose-500 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={t('minimap.toolExcludeRect')}
          >
            <SquareX className="w-3 h-3" />
          </button>
          <button
            onClick={() => void applyOverridesPatch({ include_rects: [], exclude_rects: [] })}
            className="p-1 rounded bg-slate-800 hover:bg-rose-600"
            data-mp-tooltip="" aria-label={t('minimap.clearRects')}
          >
            <Trash2 className="w-3 h-3" />
          </button>
          <button
            onClick={() => void handleToggleWindowMode()}
            className={`p-1 rounded ${isWindowed ? 'bg-indigo-500 text-white hover:bg-indigo-400' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={isWindowed ? t('minimap.switchToOverlay') : t('minimap.switchToWindowed')}
          >
            {isWindowed ? <Layers className="w-3 h-3" /> : <AppWindow className="w-3 h-3" />}
          </button>
          <button
            onClick={() => void handleToggleAllowCapture()}
            disabled={isWindowed}
            className={`p-1 rounded ${
              isWindowed || allowCapture
                ? 'bg-emerald-600/90 text-white hover:bg-emerald-500'
                : 'bg-amber-600/90 text-white hover:bg-amber-500'
            } ${isWindowed ? 'opacity-90 cursor-default' : ''}`}
            data-mp-tooltip="" aria-label={
              isWindowed
                ? t('minimap.captureAlwaysAllowedWindowed')
                : allowCapture
                  ? t('minimap.captureAllowed')
                  : t('minimap.captureProtected')
            }
          >
            {isWindowed || allowCapture ? <Eye className="w-3 h-3" /> : <Shield className="w-3 h-3" />}
          </button>
          <button
            onClick={toggleBaseLayer}
            className={`p-1 rounded ${baseLayer === 'cache' ? 'bg-emerald-500 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={baseLayer === 'scan' ? t('minimap.switchToCacheLayer') : t('minimap.switchToScanLayer')}
          >
            <MapIcon className="w-3 h-3" />
          </button>
          <button
            onClick={toggleShowTrail}
            className={`p-1 rounded ${showTrail ? 'bg-sky-500/90 text-slate-950' : 'bg-slate-800 hover:bg-slate-700'}`}
            data-mp-tooltip="" aria-label={showTrail ? t('minimap.hideGpsTrail') : t('minimap.showGpsTrail')}
          >
            <Route className="w-3 h-3" />
          </button>
          <button
            onClick={() => void handleClearTrail()}
            className="p-1 rounded bg-slate-800 hover:bg-amber-600"
            data-mp-tooltip="" aria-label={t('minimap.clearGpsTrail')}
          >
            <Eraser className="w-3 h-3" />
          </button>
          {availableLayers.length > 1 && (
            <button
              onClick={() => {
                if (layerFilter === null) setLayerFilter(availableLayers[0]);
                else {
                  const idx = availableLayers.indexOf(layerFilter);
                  setLayerFilter(idx >= 0 && idx + 1 < availableLayers.length ? availableLayers[idx + 1] : null);
                }
              }}
              className="px-1 py-0.5 rounded bg-slate-800 hover:bg-slate-700 font-mono text-[10px]"
              data-mp-tooltip="" aria-label={t('minimap.cycleElevationLayer')}
            >
              {layerFilter === null ? t('minimap.layerAll') : `L${layerFilter}`}
            </button>
          )}
          <button
            onClick={() => void handleSaveScreenshot()}
            className="p-1 rounded bg-slate-800 hover:bg-sky-600"
            data-mp-tooltip="" aria-label={t('minimap.saveScreenshot')}
          >
            <Camera className="w-3 h-3" />
          </button>
          {!isWindowed && (
            <Slider
              label={t('minimap.opacity')}
              percent
              step={1}
              min={30}
              max={100}
              value={Math.round(opacity * 100)}
              onChange={value => {
                const next = value / 100;
                setOpacity(next);
                syncPrefsToMain({ opacity: next });
              }}
              className="w-12"
            />
          )}
          {!snapshot?.active && islands.length > 0 && (
            <SelectDropdown value={activeIslandId} onChange={setPreviewIslandId}
              className="min-w-0 max-w-[92px]" triggerClassName="!h-6 !px-1 !text-[10px]"
              ariaLabel={t('minimap.selectIsland')} minMenuWidth={148}
              options={islands.map(isl => ({ value: isl.island_id, label: `${isl.planet_name} (${isl.tree_count})` }))} />
          )}
          <button
            onClick={() => void invoke('close_minimap_window')}
            className="ml-auto p-1 rounded bg-slate-800 hover:bg-rose-600"
            data-mp-tooltip="" aria-label={t('minimap.close')}
          >
            <X className="w-3 h-3" />
          </button>
        </div>
      )}

      <div ref={containerRef} className="relative flex-1 min-h-0">
        <canvas
          ref={canvasRef}
          onPointerDown={handleCanvasPointerDown}
          onPointerMove={handleCanvasPointerMove}
          onPointerUp={handleCanvasPointerUp}
          onWheel={handleWheel}
          className={`w-full h-full block ${interactive ? (tool === 'toggle' ? 'cursor-pointer' : 'cursor-crosshair') : ''}`}
        />
        {!activeIslandId && (
          <div className="absolute inset-0 flex items-center justify-center text-xs text-slate-300/90 px-3 text-center pointer-events-none">
            {t('minimap.noCache')}
          </div>
        )}
      </div>

      {interactive && pendingTarget && activeIslandMeta && (checking || landing) && (
        <div className="flex shrink-0 flex-wrap items-center gap-1 bg-slate-900/95 px-2 py-1 text-[10px] text-white">
          <span className="flex-1">{!landing ? t('islandMap.checking') :
            pointShifted({ x: pendingTarget[0], y: pendingTarget[1] }, landing, activeIslandMeta.tile_px)
              ? t('islandMap.landing') + ' ' + Math.floor(landing.x / activeIslandMeta.tile_px) + ', ' + Math.floor(landing.y / activeIslandMeta.tile_px)
              : t('islandMap.selectOnly')}
            {review && <span className="block text-slate-300">{review.plan.seconds == null
              ? t('islandMap.landingOnly')
              : (review.simulated ? t('islandMap.simulate') : t('islandMap.currentPos')) + ' · ' +
                review.plan.meters + ' m · ' + review.plan.seconds + ' s'}</span>}
          </span>
          {landing && !navigating && <button className="rounded bg-slate-700 px-1.5 py-1"
            title={t('islandMap.markHelp')} onClick={() => {
              void route.markTarget(landing).then(() => {
                setPendingTarget(null);
                setReview(undefined);
                showNotice(t('islandMap.marked'));
              }).catch((err) => showNotice(t('islandMap.' + String(err), String(err))));
            }}>{t('islandMap.markOnly')}</button>}
          <button className="rounded bg-cyan-600 px-1.5 py-1 disabled:opacity-40"
            disabled={!landing || (navigating && !canReplace)}
            onClick={() => {
              if (!landing) return;
              void route.launch([landing]).catch((err) => showNotice(String(err)));
              setPendingTarget(null);
              setReview(undefined);
            }}>{t(canReplace ? 'islandMap.replace' : 'islandMap.begin')}</button>
          <button className="p-1" onClick={() => { requestNo.current++; setPendingTarget(null); setReview(undefined); }}
            aria-label={t('islandMap.cancel')}><X size={12} /></button>
        </div>
      )}
      {routeStatus && (navigating || (!pendingTarget && route.sameMap)) && (
        <div role="status" className="flex shrink-0 items-center gap-1 bg-slate-950/95 px-2 py-1 text-[10px] text-white">
          <span className="min-w-0 flex-1 truncate">
            {t('islandMap.' + routeStatus.state)}
            {routeStatus.reason ? ' · ' + t('islandMap.' + routeStatus.reason, routeStatus.reason)
              : navigating && !routeStatus.legacy ? ' · ' + t('islandMap.remaining', { count: routeStatus.remaining }) : ''}
          </span>
          {interactive && navigating && <button className="rounded bg-rose-600 px-1.5 py-1" disabled={routeStatus.state === 'stopping'}
            onClick={() => void route.control('stop').catch((err) => showNotice(String(err)))}>{t('islandMap.stop')}</button>}
        </div>
      )}
      {poseDisplay && (
        <div
          data-mp-tooltip={poseDisplay.tooltip}
          className="flex items-center justify-between gap-2 px-2 py-0.5 bg-slate-950/85 border-t border-slate-800/70 text-[10px] leading-tight shrink-0"
        >
          <span className="font-mono tabular-nums tracking-tight text-sky-200 truncate">
            {poseDisplay.text}
          </span>
          {poseDisplay.tierBadge && (
            <span className="font-mono text-[9px] px-1 rounded bg-slate-800/90 text-slate-200 shrink-0">
              {poseDisplay.tierBadge}
            </span>
          )}
        </div>
      )}

      <div className="flex items-center justify-between gap-2 px-2 py-0.5 bg-slate-950/75 text-[10px] leading-tight shrink-0">
        <span className="font-mono font-semibold text-amber-300">
          {activeGps && activeGps.segment_total > 0
            ? `S${activeGps.segment_index}/${activeGps.segment_total}`
            : `${done}/${total}`}
        </span>
        <span className="truncate text-slate-200/90 flex-1">{statusLabel}</span>
        {activeGps && (
          <span className="font-mono text-[9px] text-sky-300/90 shrink-0">
            M:{activeGps.map_opens} ±{Number(activeGps.drift_cells ?? 0).toFixed(1)}c
          </span>
        )}
        <span className="px-1 rounded bg-slate-700/80 text-slate-100 uppercase">
          {viewMode === 'follow' ? t('minimap.badgeFollow') : t('minimap.badgeOverview')}
        </span>
      </div>
    </div>
  );
};

export default MinimapOverlay;
