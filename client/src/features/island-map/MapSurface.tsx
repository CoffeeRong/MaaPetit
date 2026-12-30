import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react';
import { Crosshair, LocateFixed, Minus, Plus, Scan } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { drawPin, renderMinimapCanvas, screenToWorld, worldToScreen } from '@/island/minimapCanvas';
import type { IslandSummary, MinimapSnapshot, MinimapWaypoint, RectTuple, ViewportTransform } from '@/island/minimapTypes';
import { contains } from '@/island/mapCoordinates';
import { cellLabel, rectangle, viewport, zoomAt, type Camera, type MapLayer, type MapTool, type Point } from './geometry';
import { scanBounds } from './scanBounds';
import { pointShifted } from '@/island/islandRoute';
import { paintReplay, type ReplayFrame } from './replay';
import { paintPatrol } from './patrolLayer';
import { paintReview, pickTree } from '@/island/treeReview';
import { nearestSite, type PatrolLayer } from './patrol';
import type { Atlas } from '@/island/useIslandAtlas';

interface SurfaceProps {
  island: IslandSummary;
  atlas: Atlas;
  snapshot: MinimapSnapshot | null;
  layer: MapLayer;
  tool: MapTool;
  replay?: ReplayFrame;
  patrol?: PatrolLayer;
  onSite?: (id?: string) => void;
  review?: { selected?: string; select: (id?: string) => void };
  readOnly?: boolean;
  selection: Point | null;
  showTrees: boolean;
  showTrail: boolean;
  showPlayer: boolean;
  showPath: boolean;
  showObstacles: boolean;
  layerFilter: number | null;
  onPick: (point: Point, tool: MapTool) => void;
  onBlock: (rect: RectTuple) => void;
  origin?: Point | null;
  searchHint?: Point | null;
  player?: Point | null;
  goals?: Point[];
  path?: MinimapWaypoint[];
  actualGoals?: Point[];
}

type Drag = { id: number; start: Point; view: ViewportTransform; draw: boolean };

function paint(canvas: HTMLCanvasElement, vp: ViewportTransform, props: SurfaceProps, rect: RectTuple | null, imageBounds?: RectTuple) {
  const { island, atlas, snapshot, layer, showTrees, showTrail, selection, goals, origin, actualGoals, path } = props;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const dpr = window.devicePixelRatio || 1;
  const cssW = canvas.clientWidth;
  const cssH = canvas.clientHeight;
  if (canvas.width !== Math.round(cssW * dpr)) canvas.width = Math.round(cssW * dpr);
  if (canvas.height !== Math.round(cssH * dpr)) canvas.height = Math.round(cssH * dpr);
  const live = snapshot?.gps?.mode !== 'rehearse' ? snapshot : null;
  renderMinimapCanvas({
    ctx, cssW, cssH, dpr, viewport: vp, imageBounds, panoImg: atlas.scan, cacheImg: atlas.cache,
    baseLayer: layer === 'cache' ? 'cache' : 'scan', terrainOpacity: layer === 'blend' ? 0.52 : 0,
    worldW: island.pano_w, worldH: island.pano_h, tilePx: island.tile_px, viewMode: 'overview', zoom: 1,
    displayPose: props.showPlayer ? live?.pose ?? null : null, trees: showTrees && !props.review ? live?.trees?.length ? live.trees : atlas.trees : [],
    overrides: atlas.overrides, currentPath: props.showPath ? path?.length ? path : live?.current_path ?? [] : [],
    layerFilter: props.layerFilter, showObstacles: props.showObstacles,
    remainingRouteIds: [], currentTargetId: live?.current_target_id ?? null, gps: snapshot?.gps, showTrail,
    targetPoint: selection ? [selection.x, selection.y] : live?.target_xy,
    draftRect: rect && { kind: 'exclude', rect }, pulsePhase: 0,
  });
  ctx.save();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (props.review) paintReview(ctx, vp, atlas.trees, atlas.overrides.tree_marks ?? {}, props.review.selected);
  if (props.patrol) paintPatrol(ctx, vp, { ...props.patrol, path: props.showPath ? props.patrol.path : undefined }, island.tile_px);
  if (props.replay) paintReplay(ctx, vp, island.tile_px, props.replay);
  if (!live?.pose && props.showPlayer && props.player && (!origin || pointShifted(props.player, origin, island.tile_px))) {
    drawPin(ctx, vp, props.player, '●', '#0f766e');
  }
  if (props.searchHint) drawPin(ctx, vp, props.searchHint, '?', '#7c3aed');
  if (origin) drawPin(ctx, vp, origin, 'S', '#0f766e');
  goals?.forEach((goal, i) => {
    const landing = actualGoals?.[i];
    if (landing && pointShifted(goal, landing, island.tile_px)) {
      ctx.beginPath();
      ctx.moveTo(...worldToScreen(goal.x, goal.y, vp));
      ctx.lineTo(...worldToScreen(landing.x, landing.y, vp));
      ctx.strokeStyle = '#ffedd5';
      ctx.lineWidth = 2;
      ctx.setLineDash([3, 3]);
      ctx.stroke();
      ctx.setLineDash([]);
      drawPin(ctx, vp, landing, '✓', '#b45309');
    }
    const mark = landing && !pointShifted(goal, landing, island.tile_px) ? landing : goal;
    drawPin(ctx, vp, mark, String(i + 1), '#1d4ed8');
  });
  ctx.restore();
}

function localPoint(event: Pick<PointerEvent<HTMLCanvasElement>, 'currentTarget' | 'clientX' | 'clientY'>) {
  const bounds = event.currentTarget.getBoundingClientRect();
  return { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
}

function unproject(position: Point, vp: ViewportTransform) {
  const [x, y] = screenToWorld(position.x, position.y, vp);
  return { x, y };
}

export default function MapSurface(props: SurfaceProps) {
  const { t } = useTranslation();
  const { island, tool, onPick, onBlock, player: actor } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<Drag | null>(null);
  const pick = useRef(onPick);
  pick.current = (point, action) => {
    if (props.review) props.review.select(pickTree(props.atlas.trees, point, vp.scale));
    else if (props.patrol) props.onSite?.(nearestSite(props.patrol.sites, point, 14 / vp.scale));
    else onPick(point, action);
  };
  const pendingPick = useRef<{ timer: number; point: Point; screen: Point } | null>(null);
  useEffect(() => () => {
    if (pendingPick.current) window.clearTimeout(pendingPick.current.timer);
    pendingPick.current = null;
  }, [tool]);
  const initial = { x: island.pano_w / 2, y: island.pano_h / 2, zoom: 1 };
  const [camera, setCamera] = useState<Camera>(initial);
  const selected = props.review?.selected;
  useEffect(() => {
    const tree = selected && props.atlas.trees.find(t => t.id === selected);
    if (tree) setCamera(last => ({ x: tree.x, y: tree.y, zoom: Math.max(4, last.zoom) }));
  }, [selected, props.atlas.trees]);
  const [frame, setFrame] = useState({ width: 1, height: 1 });
  const [draft, setDraft] = useState<RectTuple | null>(null);
  const [menu, setMenu] = useState<{ screen: Point; point: Point }>();
  const [hover, setHover] = useState<Point>();
  const scan = props.atlas.scan;
  // A thumbnail's maximal rectangle can omit verified tidal cells beside a transparent HUD notch.
  const bounds = useMemo(() => scan ? island.display_bounds ?? scanBounds(scan, island.pano_w, island.pano_h) : undefined,
    [scan, island.display_bounds, island.pano_w, island.pano_h]);
  const crop = props.layer === 'cache' ? undefined : bounds;
  const vp = viewport(frame, island, camera, crop);
  const inView = (point: Point) => contains(island, point, crop);
  const middle = { x: frame.width / 2, y: frame.height / 2 };
  useLayoutEffect(() => {
    const node = canvas.current!;
    const measure = () => setFrame({ width: node.clientWidth, height: node.clientHeight });
    const resize = new ResizeObserver(measure);
    measure();
    resize.observe(node);
    return () => resize.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (canvas.current) paint(canvas.current, vp, props, draft, crop);
  }, [props, frame, camera, draft, crop]);
  useEffect(() => {
    const node = canvas.current!;
    const wheel = (ev: WheelEvent) => {
      ev.preventDefault();
      const bounds = node.getBoundingClientRect();
      const focus = { x: ev.clientX - bounds.left, y: ev.clientY - bounds.top };
      setMenu(undefined);
      setCamera((prev) => zoomAt(frame, island, prev, focus, ev.deltaY < 0 ? 1.25 : 0.8, crop));
    };
    node.addEventListener('wheel', wheel, { passive: false });
    return () => node.removeEventListener('wheel', wheel);
  }, [island, frame, crop]);

  function move(event: PointerEvent<HTMLCanvasElement>) {
    const pos = localPoint(event);
    const at = unproject(pos, vp);
    const current = drag.current;
    setHover(inView(at) ? at : undefined);
    if (!current || current.id !== event.pointerId) return;
    if (current.draw) {
      if (inView(at)) setDraft(rectangle(unproject(current.start, current.view), at));
    } else {
      const center = unproject({ x: middle.x + current.start.x - pos.x, y: middle.y + current.start.y - pos.y }, current.view);
      setCamera((prev) => ({ ...center, zoom: prev.zoom }));
    }
  }

  function finish(event: PointerEvent<HTMLCanvasElement>) {
    const current = drag.current;
    if (!current || event.pointerId !== current.id) return;
    drag.current = null;
    setDraft(null);
    const pos = localPoint(event);
    const point = unproject(pos, current.view);
    if (!inView(point)) return;
    if (current.draw) {
      const zone = rectangle(unproject(current.start, current.view), point);
      if (zone[2] >= island.tile_px && zone[3] >= island.tile_px) onBlock(zone);
    } else if (!props.readOnly && Math.hypot(pos.x - current.start.x, pos.y - current.start.y) < 4) {
      // A double click focuses the camera and must not also add a waypoint.
      const queued = pendingPick.current;
      if (queued) {
        window.clearTimeout(queued.timer);
        pendingPick.current = null;
        if (Math.hypot(queued.screen.x - pos.x, queued.screen.y - pos.y) < 5) return;
        pick.current(queued.point, tool);
      }
      const timer = window.setTimeout(() => {
        pendingPick.current = null;
        pick.current(point, tool);
      }, 240);
      pendingPick.current = { timer, point, screen: pos };
    }
  }

  return (
    <div className="atlas-surface relative min-h-0 min-w-0 overflow-hidden rounded-xl border border-border">
      <canvas ref={canvas} className="absolute inset-0 size-full touch-none cursor-crosshair"
        aria-label={t('islandMap.title')} onPointerMove={move} onPointerUp={finish}
        onPointerLeave={() => setHover(undefined)}
        onPointerCancel={() => { setDraft(null); drag.current = null; }}
        onPointerDown={(event) => {
          setMenu(undefined);
          if (event.button !== 0 || drag.current) return;
          const start = localPoint(event);
          const draw = !props.readOnly && (tool === 'block' || tool === 'area');
          if (draw && !inView(unproject(start, vp))) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          drag.current = { id: event.pointerId, start, view: vp, draw };
        }}
        onDoubleClick={(event) => {
          if (pendingPick.current) window.clearTimeout(pendingPick.current.timer);
          pendingPick.current = null;
          const p = unproject(localPoint(event), vp);
          if (inView(p)) setCamera({ ...p, zoom: Math.max(camera.zoom, 3) });
        }}
        onContextMenu={(event) => {
          event.preventDefault();
          const screen = localPoint(event);
          const point = unproject(screen, vp);
          if (!props.review && !props.patrol && !props.readOnly && inView(point)) setMenu({ screen, point });
        }} />
      {menu && <div role="group" className="absolute z-10 grid gap-1 rounded-lg border border-border bg-bg-primary p-1 shadow-lg"
        style={{ left: Math.max(0, Math.min(menu.screen.x, frame.width - 155)), top: Math.max(0, Math.min(menu.screen.y, frame.height - 155)) }}
        onKeyDown={(event) => { if (event.key === 'Escape') setMenu(undefined); }}>
          {(island.map_source === 'visual' ? ['marker'] as const : ['point', 'origin', 'marker', 'block'] as const).map((mode) =>
          <button key={mode} type="button" onClick={() => { onPick(menu.point, mode); setMenu(undefined); }}>{t('islandMap.' + mode)}</button>)}
      </div>}
      <div className="atlas-float absolute right-3 top-8 grid">
        <button title={t('islandMap.zoomIn')} onClick={() => setCamera(zoomAt(frame, island, camera, middle, 1.4, crop))}><Plus /></button>
        <button title={t('islandMap.zoomOut')} onClick={() => setCamera(zoomAt(frame, island, camera, middle, 1 / 1.4, crop))}><Minus /></button>
        <button title={t('islandMap.fit')} onClick={() => setCamera(initial)}><Scan /></button>
        <button title={t('islandMap.locate')} disabled={!actor} onClick={() => actor && setCamera({ x: actor.x, y: actor.y, zoom: Math.max(camera.zoom, 3) })}><LocateFixed /></button>
      </div>
      <div className="atlas-float pointer-events-none absolute bottom-3 left-3 flex items-center gap-2 px-2 py-1 font-mono text-xs tabular-nums">
        <Crosshair />{hover ? cellLabel(hover, island) : '—'} <span className="text-text-muted">{Math.round(camera.zoom * 100)}%</span>
      </div>
    </div>
  );
}
