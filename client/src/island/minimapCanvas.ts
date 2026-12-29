/** High-DPI Canvas 渲染器与屏幕 ↔ 世界坐标换算（纯函数，无 React 状态耦合）。 */
import type { Coordinate } from './islandRoute';
import type {
  MinimapBaseLayer,
  MinimapGpsState,
  MinimapOverrides,
  MinimapPose,
  MinimapTreeItem,
  MinimapViewMode,
  MinimapWaypoint,
  RectTuple,
  ViewportTransform,
} from './minimapTypes';

export interface MinimapRenderInput {
  ctx: CanvasRenderingContext2D;
  cssW: number;
  cssH: number;
  dpr: number;
  panoImg: HTMLImageElement | null;
  cacheImg?: HTMLImageElement | null;
  baseLayer?: MinimapBaseLayer;
  viewport?: ViewportTransform;
  imageBounds?: RectTuple;
  terrainOpacity?: number;
  worldW: number;
  worldH: number;
  tilePx?: number;
  viewMode: MinimapViewMode;
  zoom: number;
  displayPose: MinimapPose | null;
  trees: MinimapTreeItem[];
  overrides: MinimapOverrides;
  currentPath: MinimapWaypoint[];
  previewStart?: Coordinate;
  remainingRouteIds: string[];
  currentTargetId: string | null;
  targetPoint?: [number, number] | null;
  draftRect: { kind: 'include' | 'exclude'; rect: RectTuple } | null;
  pulsePhase: number;
  gps?: MinimapGpsState | null;
  showTrail?: boolean;
  showObstacles?: boolean;
  layerFilter?: number | null;
  planRevealT?: number;
}

export function drawPin(ctx: CanvasRenderingContext2D, vp: ViewportTransform, point: Coordinate, title: string, accent: string, radius = 11) {
  const [x, y] = worldToScreen(point.x, point.y, vp);
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fillStyle = accent;
  ctx.fill();
  ctx.strokeStyle = 'white';
  ctx.lineWidth = 1.8;
  ctx.stroke();
  ctx.fillStyle = 'white';
  ctx.font = `bold ${radius + 1}px system-ui`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(title, x, y);
}

/** 计算正北局部跟随或全岛自适应总览的仿射视口参数。 */
export function computeViewportTransform(
  cssW: number,
  cssH: number,
  worldW: number,
  worldH: number,
  viewMode: MinimapViewMode,
  zoom: number,
  pose: MinimapPose | null,
): ViewportTransform {
  const safeW = Math.max(1, worldW);
  const safeH = Math.max(1, worldH);
  // Keep the entire scan reachable even when the toolbar wraps in a small window.
  const baseFit = Math.min(Math.max(1, cssW - 12) / safeW, Math.max(1, cssH - 12) / safeH);

  if (viewMode === 'overview' || !pose) {
    return {
      scale: baseFit,
      offsetX: (cssW - safeW * baseFit) * 0.5,
      offsetY: (cssH - safeH * baseFit) * 0.5,
      worldW: safeW,
      worldH: safeH,
    };
  }

  const clampedZoom = Math.max(0.75, Math.min(3.0, zoom));
  const scale = Math.max(baseFit, baseFit * clampedZoom * 1.45);
  return {
    scale,
    offsetX: cssW * 0.5 - pose.x * scale,
    offsetY: cssH * 0.5 - pose.y * scale,
    worldW: safeW,
    worldH: safeH,
  };
}

export function worldToScreen(x: number, y: number, vp: ViewportTransform): [number, number] {
  return [vp.offsetX + x * vp.scale, vp.offsetY + y * vp.scale];
}

export function screenToWorld(sx: number, sy: number, vp: ViewportTransform): [number, number] {
  const inv = 1 / Math.max(1e-4, vp.scale);
  return [(sx - vp.offsetX) * inv, (sy - vp.offsetY) * inv];
}

/** 查找距离屏幕点击位置最近且在命中半径内的树点。 */
export function pickTreeAtScreen(
  sx: number,
  sy: number,
  trees: MinimapTreeItem[],
  vp: ViewportTransform,
  hitRadiusPx = 12,
): MinimapTreeItem | null {
  let best: MinimapTreeItem | null = null;
  let bestDist = hitRadiusPx;
  for (const t of trees) {
    const [tx, ty] = worldToScreen(t.x, t.y, vp);
    const d = Math.hypot(tx - sx, ty - sy);
    if (d <= bestDist) {
      bestDist = d;
      best = t;
    }
  }
  return best;
}

function drawHatchRect(
  ctx: CanvasRenderingContext2D,
  rect: RectTuple,
  vp: ViewportTransform,
  kind: 'include' | 'exclude',
  isDraft = false,
): void {
  const [x, y, rw, rh] = rect;
  const [sx, sy] = worldToScreen(x, y, vp);
  const sw = rw * vp.scale;
  const sh = rh * vp.scale;
  if (sw < 1 || sh < 1) return;

  ctx.save();
  ctx.fillStyle =
    kind === 'include'
      ? isDraft ? 'rgba(52, 211, 153, 0.24)' : 'rgba(52, 211, 153, 0.12)'
      : isDraft ? 'rgba(248, 113, 113, 0.24)' : 'rgba(248, 113, 113, 0.13)';
  ctx.fillRect(sx, sy, sw, sh);

  if (kind === 'exclude') {
    ctx.beginPath();
    ctx.rect(sx, sy, sw, sh);
    ctx.clip();
    ctx.strokeStyle = 'rgba(248, 113, 113, 0.32)';
    ctx.lineWidth = 1;
    const step = 10;
    for (let d = -sh; d < sw + sh; d += step) {
      ctx.moveTo(sx + d, sy);
      ctx.lineTo(sx + d - sh, sy + sh);
    }
    ctx.stroke();
  }

  ctx.setLineDash([5, 4]);
  ctx.strokeStyle = kind === 'include' ? 'rgba(52, 211, 153, 0.92)' : 'rgba(248, 113, 113, 0.92)';
  ctx.lineWidth = isDraft ? 2 : 1.5;
  ctx.strokeRect(sx, sy, sw, sh);
  ctx.restore();
}

function resolveEffectiveState(
  tree: MinimapTreeItem,
  currentTargetId: string | null,
  excludedSet: Set<string>,
  forcedSet: Set<string>,
  fpSet: Set<string>,
): string {
  if (tree.id === currentTargetId) return 'target';
  if (tree.state === 'done') return 'done';
  if (tree.state === 'unreachable') return 'unreachable';
  if (!forcedSet.has(tree.id)) {
    if (fpSet.has(tree.id) || tree.state === 'false_positive') return 'false_positive';
    if (excludedSet.has(tree.id) || tree.state === 'excluded') return 'excluded';
  }
  return 'pending';
}

function drawTreeMarker(
  ctx: CanvasRenderingContext2D,
  tree: MinimapTreeItem,
  state: string,
  vp: ViewportTransform,
  pulsePhase: number,
  r: number,
): void {
  const [sx, sy] = worldToScreen(tree.x, tree.y, vp);

  ctx.save();
  if (state === 'target') {
    const pr = r + 3.5 + Math.sin(pulsePhase) * 2.4;
    ctx.beginPath();
    ctx.arc(sx, sy, pr, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(250, 204, 21, 0.95)';
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  if (state === 'excluded' || state === 'false_positive') {
    const col = state === 'false_positive' ? '#f87171' : '#9ca3af';
    ctx.strokeStyle = 'rgba(15, 23, 42, 0.85)';
    ctx.lineWidth = 3.2;
    ctx.beginPath();
    ctx.moveTo(sx - r * 0.75, sy - r * 0.75);
    ctx.lineTo(sx + r * 0.75, sy + r * 0.75);
    ctx.moveTo(sx + r * 0.75, sy - r * 0.75);
    ctx.lineTo(sx - r * 0.75, sy + r * 0.75);
    ctx.stroke();
    ctx.strokeStyle = col;
    ctx.lineWidth = 1.7;
    ctx.stroke();
    ctx.restore();
    return;
  }

  if (state === 'done') {
    ctx.beginPath();
    ctx.arc(sx, sy, r * 0.85, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(71, 85, 105, 0.72)';
    ctx.fill();
    ctx.strokeStyle = '#cbd5e1';
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(sx - r * 0.4, sy);
    ctx.lineTo(sx - r * 0.08, sy + r * 0.35);
    ctx.lineTo(sx + r * 0.45, sy - r * 0.32);
    ctx.stroke();
    ctx.restore();
    return;
  }

  if (state === 'unreachable') {
    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, Math.PI * 2);
    ctx.strokeStyle = '#fb923c';
    ctx.lineWidth = 1.8;
    ctx.stroke();
    ctx.fillStyle = '#fb923c';
    ctx.font = `bold ${Math.max(8, Math.round(r * 1.5))}px sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('!', sx, sy + 0.5);
    ctx.restore();
    return;
  }

  // 待砍树：plain 绿圈 / fruit 橙黄双圈带点（暗描边确保雪地与夜滩均清晰可读）。
  ctx.beginPath();
  ctx.arc(sx, sy, r + Math.min(1, r * 0.3), 0, Math.PI * 2);
  ctx.fillStyle = 'rgba(15, 23, 42, 0.65)';
  ctx.fill();

  if (tree.species === 'fruit') {
    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, Math.PI * 2);
    ctx.fillStyle = tree.has_fruit_now ? 'rgba(249, 115, 22, 0.90)' : 'rgba(249, 115, 22, 0.42)';
    ctx.fill();
    ctx.strokeStyle = '#fde047';
    ctx.lineWidth = Math.min(1.5, r * 0.5);
    ctx.stroke();
    if (tree.has_fruit_now && r >= 2.5) {
      ctx.beginPath();
      ctx.arc(sx, sy, Math.max(1.4, r * 0.32), 0, Math.PI * 2);
      ctx.fillStyle = '#fef9c3';
      ctx.fill();
    }
  } else {
    ctx.beginPath();
    ctx.arc(sx, sy, r * 0.88, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(34, 197, 94, 0.88)';
    ctx.fill();
    ctx.strokeStyle = '#dcfce7';
    ctx.lineWidth = Math.min(1.1, r * 0.4);
    ctx.stroke();
  }
  ctx.restore();
}

function drawPlayerPose(
  ctx: CanvasRenderingContext2D,
  pose: MinimapPose,
  vp: ViewportTransform,
  gps: MinimapGpsState | null | undefined,
  tilePx: number,
  pulsePhase: number,
): void {
  const [sx, sy] = worldToScreen(pose.x, pose.y, vp);
  const driftPx = gps && Number.isFinite(gps.drift_cells) && gps.drift_cells > 0
    ? gps.drift_cells * Math.max(1, tilePx)
    : pose.sigma_xy;
  const sigmaR = Math.max(6, Math.min(90, Math.max(pose.sigma_xy, driftPx) * vp.scale));

  ctx.save();
  // 相机视野扇形（Camera FOV Cone，±25°，0°=北 -y 顺时针）。
  if (pose.yaw_known !== false || gps) {
    const camYaw = gps && Number.isFinite(gps.camera_yaw_deg) ? gps.camera_yaw_deg : pose.yaw_deg;
    const fovRad = ((camYaw - 90) * Math.PI) / 180;
    const halfAngle = (25 * Math.PI) / 180;
    const fovLen = Math.max(18, Math.min(44, 24 + vp.scale * 4));
    ctx.beginPath();
    ctx.moveTo(sx, sy);
    ctx.arc(sx, sy, fovLen, fovRad - halfAngle, fovRad + halfAngle);
    ctx.closePath();
    ctx.fillStyle = 'rgba(56, 189, 248, 0.22)';
    ctx.fill();
  }

  // 半透明漂移/sigma 误差圆。
  ctx.beginPath();
  ctx.arc(sx, sy, sigmaR, 0, Math.PI * 2);
  ctx.fillStyle = 'rgba(251, 146, 60, 0.14)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(251, 146, 60, 0.65)';
  ctx.lineWidth = 1.2;
  ctx.stroke();

  // 实时脉动波纹
  const ripple = (pulsePhase * 0.18) % 1;
  ctx.beginPath();
  ctx.arc(sx, sy, 5.5 + ripple * 9.0, 0, Math.PI * 2);
  ctx.strokeStyle = `rgba(56, 189, 248, ${(0.55 * (1 - ripple)).toFixed(3)})`;
  ctx.lineWidth = 1.2;
  ctx.stroke();

  // 航向未知时只画中性点位，避免把初始 0° 画成“朝北”误导操作。
  if (pose.yaw_known === false) {
    ctx.beginPath();
    ctx.arc(sx, sy, 4.8, 0, Math.PI * 2);
    ctx.fillStyle = '#ff7a18';
    ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1.6;
    ctx.stroke();
    ctx.restore();
    return;
  }

  // 按罗盘航向旋转亮橙等腰朝向箭头（0°=北 -y, 顺时针正）。
  const bodyYaw = gps && Number.isFinite(gps.body_yaw_deg) ? gps.body_yaw_deg : pose.yaw_deg;
  ctx.translate(sx, sy);
  ctx.rotate((bodyYaw * Math.PI) / 180);
  ctx.beginPath();
  ctx.moveTo(0, -9.5);
  ctx.lineTo(6.5, 6.5);
  ctx.lineTo(0, 3.2);
  ctx.lineTo(-6.5, 6.5);
  ctx.closePath();
  ctx.fillStyle = '#ff7a18';
  ctx.fill();
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 1.6;
  ctx.stroke();
  ctx.restore();
}

function drawGpsObstaclesAndSteps(
  ctx: CanvasRenderingContext2D,
  gps: MinimapGpsState,
  vp: ViewportTransform,
  tilePx: number,
  layerFilter: number | null,
): void {
  const cellSide = Math.max(3.5, Math.min(20, Math.max(1, tilePx) * vp.scale));
  const half = cellSide * 0.5;
  const visibleLayer = (ly: number) => layerFilter === null || ly === layerFilter;

  ctx.save();
  // 台阶跳点（翠绿圆角方块）
  for (const [x, y, ly] of gps.step_cells ?? []) {
    if (!visibleLayer(ly)) continue;
    const [sx, sy] = worldToScreen(x, y, vp);
    ctx.fillStyle = 'rgba(52, 211, 153, 0.52)';
    ctx.strokeStyle = 'rgba(16, 185, 129, 0.92)';
    ctx.lineWidth = 1.1;
    ctx.fillRect(sx - half, sy - half, cellSide, cellSide);
    ctx.strokeRect(sx - half, sy - half, cellSide, cellSide);
  }

  // 软障碍（琥珀色空心框）
  for (const [x, y, ly] of gps.soft_obstacles ?? []) {
    if (!visibleLayer(ly)) continue;
    const [sx, sy] = worldToScreen(x, y, vp);
    ctx.strokeStyle = 'rgba(245, 158, 11, 0.90)';
    ctx.fillStyle = 'rgba(245, 158, 11, 0.20)';
    ctx.lineWidth = 1.3;
    ctx.fillRect(sx - half * 1.15, sy - half * 1.15, cellSide * 1.15, cellSide * 1.15);
    ctx.strokeRect(sx - half * 1.15, sy - half * 1.15, cellSide * 1.15, cellSide * 1.15);
  }

  // 硬障碍（深红填充块）
  for (const [x, y, ly] of gps.hard_obstacles ?? []) {
    if (!visibleLayer(ly)) continue;
    const [sx, sy] = worldToScreen(x, y, vp);
    ctx.fillStyle = 'rgba(239, 68, 68, 0.72)';
    ctx.strokeStyle = 'rgba(254, 202, 202, 0.90)';
    ctx.lineWidth = 1.0;
    ctx.fillRect(sx - half * 1.25, sy - half * 1.25, cellSide * 1.25, cellSide * 1.25);
    ctx.strokeRect(sx - half * 1.25, sy - half * 1.25, cellSide * 1.25, cellSide * 1.25);
  }
  ctx.restore();
}

function drawGpsTrailAndFixes(
  ctx: CanvasRenderingContext2D,
  gps: MinimapGpsState,
  vp: ViewportTransform,
  tilePx: number,
  layerFilter: number | null,
): void {
  const visibleLayer = (ly: number) => layerFilter === null || ly === layerFilter;

  // 1. 预测轨迹（天蓝柔光 + 实线，按可见高程层分段）
  const trail = gps.predicted_trail ?? [];
  if (trail.length >= 2) {
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    const drawPolyline = (strokeStyle: string, lineWidth: number) => {
      ctx.strokeStyle = strokeStyle;
      ctx.lineWidth = lineWidth;
      ctx.beginPath();
      let drawing = false;
      for (let i = 0; i < trail.length; i++) {
        const [x, y, ly] = trail[i];
        if (!visibleLayer(ly)) {
          drawing = false;
          continue;
        }
        const [sx, sy] = worldToScreen(x, y, vp);
        if (!drawing) {
          ctx.moveTo(sx, sy);
          drawing = true;
        } else {
          ctx.lineTo(sx, sy);
        }
      }
      ctx.stroke();
    };

    drawPolyline('rgba(56, 189, 248, 0.28)', 5.2);
    drawPolyline('#38bdf8', 2.2);

    // 起点绿圈 + 末端亮白蓝心（零拷贝正/倒序遍历）
    let firstVis: [number, number, number] | null = null;
    for (let i = 0; i < trail.length; i++) {
      if (visibleLayer(trail[i][2])) {
        firstVis = trail[i];
        break;
      }
    }
    let lastVis: [number, number, number] | null = null;
    for (let i = trail.length - 1; i >= 0; i--) {
      if (visibleLayer(trail[i][2])) {
        lastVis = trail[i];
        break;
      }
    }
    if (firstVis) {
      const [fx, fy] = worldToScreen(firstVis[0], firstVis[1], vp);
      ctx.beginPath();
      ctx.arc(fx, fy, 4.4, 0, Math.PI * 2);
      ctx.fillStyle = '#22c55e';
      ctx.fill();
      ctx.strokeStyle = '#0f172a';
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
    if (lastVis) {
      const [lx, ly] = worldToScreen(lastVis[0], lastVis[1], vp);
      ctx.beginPath();
      ctx.arc(lx, ly, 3.6, 0, Math.PI * 2);
      ctx.fillStyle = '#e0f2fe';
      ctx.fill();
      ctx.strokeStyle = '#0284c7';
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
    ctx.restore();
  }

  // 2. 离散 M 图观测定位锚点（橙点 + 误差圆 + pred→obs 珊瑚红偏差向量，绝不连成连续折线）
  const fixes = gps.observed_fixes ?? [];
  if (fixes.length > 0) {
    ctx.save();
    for (const fix of fixes) {
      if (!visibleLayer(fix.layer)) continue;
      const [ox, oy] = worldToScreen(fix.obs[0], fix.obs[1], vp);
      if (fix.pred) {
        const [px, py] = worldToScreen(fix.pred[0], fix.pred[1], vp);
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(ox, oy);
        ctx.strokeStyle = 'rgba(248, 113, 113, 0.88)';
        ctx.lineWidth = 1.4;
        ctx.stroke();
      }
      const errR = Math.max(3, Math.min(48, fix.error_cells * Math.max(1, tilePx) * vp.scale));
      if (fix.error_cells > 0.05) {
        ctx.beginPath();
        ctx.arc(ox, oy, errR, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(251, 146, 60, 0.70)';
        ctx.lineWidth = 1.1;
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(ox, oy, 3.3, 0, Math.PI * 2);
      ctx.fillStyle = '#fb923c';
      ctx.fill();
      ctx.strokeStyle = '#0f172a';
      ctx.lineWidth = 1.1;
      ctx.stroke();
    }
    ctx.restore();
  }
}

function drawTargetPin(
  ctx: CanvasRenderingContext2D,
  pt: [number, number],
  vp: ViewportTransform,
  pulsePhase: number,
): void {
  const [sx, sy] = worldToScreen(pt[0], pt[1], vp);
  const pulse = 7.5 + Math.sin(pulsePhase * 1.4) * 2.8;
  ctx.save();
  ctx.beginPath();
  ctx.arc(sx, sy, pulse + 3.0, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(16, 185, 129, 0.45)';
  ctx.lineWidth = 1.6;
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(sx, sy, pulse, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(56, 189, 248, 0.96)';
  ctx.lineWidth = 2.0;
  ctx.stroke();

  // 准星十字线
  ctx.strokeStyle = 'rgba(15, 23, 42, 0.88)';
  ctx.lineWidth = 3.0;
  ctx.beginPath();
  ctx.moveTo(sx - 9, sy);
  ctx.lineTo(sx + 9, sy);
  ctx.moveTo(sx, sy - 9);
  ctx.lineTo(sx, sy + 9);
  ctx.stroke();

  ctx.strokeStyle = '#38bdf8';
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(sx - 9, sy);
  ctx.lineTo(sx + 9, sy);
  ctx.moveTo(sx, sy - 9);
  ctx.lineTo(sx, sy + 9);
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(sx, sy, 3.2, 0, Math.PI * 2);
  ctx.fillStyle = '#34d399';
  ctx.fill();
  ctx.strokeStyle = '#0f172a';
  ctx.lineWidth = 1.1;
  ctx.stroke();
  ctx.restore();
}

/** 渲染单帧悬浮小地图并返回当前视口变换（供点击/框选命中测试复用）。 */
export function renderMinimapCanvas(input: MinimapRenderInput): ViewportTransform {
  const {
    ctx, cssW, cssH, dpr, panoImg, cacheImg = null, baseLayer = 'scan', worldW, worldH,
    tilePx = 16, viewMode, zoom, displayPose, trees, overrides, currentPath, remainingRouteIds,
    currentTargetId, targetPoint, draftRect, pulsePhase, gps = null, showTrail = true,
    layerFilter = null, planRevealT = 1.0,
  } = input;

  ctx.save();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);

  const vp = input.viewport ?? computeViewportTransform(cssW, cssH, worldW, worldH, viewMode, zoom, displayPose);

  const wantCache = baseLayer === 'cache';
  const activeImg = wantCache
    ? (cacheImg && cacheImg.complete && cacheImg.naturalWidth > 0 ? cacheImg : panoImg)
    : (panoImg && panoImg.complete && panoImg.naturalWidth > 0 ? panoImg : cacheImg);

  if (activeImg && activeImg.complete && activeImg.naturalWidth > 0) {
    ctx.save();
    if (input.imageBounds) {
      const [x, y, w, h] = input.imageBounds;
      const [left, top] = worldToScreen(x, y, vp);
      ctx.beginPath();
      ctx.rect(left, top, w * vp.scale, h * vp.scale);
      ctx.clip();
    }
    ctx.drawImage(activeImg, vp.offsetX, vp.offsetY, vp.worldW * vp.scale, vp.worldH * vp.scale);
    if (!wantCache && input.terrainOpacity && cacheImg?.naturalWidth && activeImg !== cacheImg) {
      ctx.save();
      ctx.globalAlpha = Math.min(1, Math.max(0, input.terrainOpacity));
      ctx.drawImage(cacheImg, vp.offsetX, vp.offsetY, vp.worldW * vp.scale, vp.worldH * vp.scale);
      ctx.restore();
    }
    if (!wantCache && gps) {
      // 扫描底图上叠加轻微暗幕，提升金色规划路径与天蓝 GPS 轨迹的可读性。
      ctx.fillStyle = 'rgba(15, 23, 42, 0.15)';
      ctx.fillRect(vp.offsetX, vp.offsetY, vp.worldW * vp.scale, vp.worldH * vp.scale);
    }
    ctx.restore();
  } else {
    ctx.fillStyle = 'rgba(30, 41, 59, 0.55)';
    ctx.fillRect(vp.offsetX, vp.offsetY, vp.worldW * vp.scale, vp.worldH * vp.scale);
  }

  for (const r of overrides.include_rects) drawHatchRect(ctx, r, vp, 'include');
  for (const r of overrides.exclude_rects) drawHatchRect(ctx, r, vp, 'exclude');
  for (const zone of overrides.nav_blocks ?? []) {
    drawHatchRect(ctx, zone, vp, 'exclude');
    const [x, y] = worldToScreen(zone[0], zone[1], vp);
    ctx.fillStyle = '#be123c';
    ctx.fillRect(x, y, zone[2] * vp.scale, 3);
  }
  if (draftRect) drawHatchRect(ctx, draftRect.rect, vp, draftRect.kind, true);

  if (gps && input.showObstacles !== false) {
    drawGpsObstaclesAndSteps(ctx, gps, vp, tilePx, layerFilter);
  }

  // 剩余 TSP 访问序虚线预览。
  if (remainingRouteIds.length >= 2) {
    const byId = new Map(trees.map((t) => [t.id, t]));
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.65)';
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    let started = false;
    for (const id of remainingRouteIds) {
      const t = byId.get(id);
      if (!t) continue;
      const [sx, sy] = worldToScreen(t.x, t.y, vp);
      if (!started) {
        ctx.moveTo(sx, sy);
        started = true;
      } else {
        ctx.lineTo(sx, sy);
      }
    }
    if (started) ctx.stroke();
    ctx.restore();
  }

  // 轨道 1：当前计划 A* 路径（金色柔光 + 流动虚线 + 展开波纹 + 黄色菱形跳跃点）。
  if (currentPath.length >= 2) {
    const clampedT = Math.max(0, Math.min(1, planRevealT));
    const eased = 1 - Math.pow(1 - clampedT, 3);
    const visCount = Math.max(2, Math.ceil(currentPath.length * eased));
    ctx.save();
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';

    // 柔光底线
    ctx.strokeStyle = 'rgba(244, 200, 93, 0.30)';
    ctx.lineWidth = 5.0;
    ctx.beginPath();
    for (let idx = 0; idx < visCount; idx++) {
      const [sx, sy] = worldToScreen(currentPath[idx].x, currentPath[idx].y, vp);
      if (idx === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    }
    ctx.stroke();

    // 金色流动虚线
    ctx.setLineDash([6, 4]);
    ctx.lineDashOffset = -((pulsePhase * 6.5) % 10);
    ctx.strokeStyle = '#f4c85d';
    ctx.lineWidth = 2.1;
    ctx.stroke();
    ctx.setLineDash([]);

    if (clampedT < 1.0) {
      const front = currentPath[Math.min(visCount - 1, currentPath.length - 1)];
      const [fx, fy] = worldToScreen(front.x, front.y, vp);
      ctx.beginPath();
      ctx.arc(fx, fy, 6 + (1 - eased) * 22, 0, Math.PI * 2);
      ctx.strokeStyle = 'rgba(56, 189, 248, 0.55)';
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }

    for (let idx = 0; idx < visCount; idx++) {
      const wp = currentPath[idx];
      if (!wp.jump) continue;
      const [sx, sy] = worldToScreen(wp.x, wp.y, vp);
      ctx.beginPath();
      ctx.moveTo(sx, sy - 4.8);
      ctx.lineTo(sx + 4.8, sy);
      ctx.lineTo(sx, sy + 4.8);
      ctx.lineTo(sx - 4.8, sy);
      ctx.closePath();
      ctx.fillStyle = '#facc15';
      ctx.fill();
      ctx.strokeStyle = '#0f172a';
      ctx.lineWidth = 1.1;
      ctx.stroke();
    }
    ctx.restore();
  }

  // 轨道 2 & 3：GPS 预测轨迹与离散观测定位锚点。
  if (gps && showTrail) {
    drawGpsTrailAndFixes(ctx, gps, vp, tilePx, layerFilter);
  }

  const excludedSet = new Set(overrides.excluded_ids);
  const forcedSet = new Set(overrides.forced_ids);
  const fpSet = new Set(overrides.runtime_false_positives);
  // Only scale down dots on the auto-fitted minimap. The island editor has its own camera.
  const radius = Math.min(7.5, 4.2 + vp.scale * 2.2);
  const shortSide = Math.min(vp.worldW, vp.worldH) * vp.scale;
  const markerRadius = input.viewport ? radius : Math.min(radius, Math.max(1.25, shortSide / 70));
  for (const t of trees) {
    const mark = overrides.tree_marks?.[t.id];
    if (mark === 'ignore') continue;
    const tree = mark && mark !== t.species ? { ...t, species: mark, has_fruit_now: false } : t;
    const eff = resolveEffectiveState(tree, currentTargetId, excludedSet, forcedSet, fpSet);
    drawTreeMarker(ctx, tree, eff, vp, pulsePhase, markerRadius);
  }

  for (const pin of overrides.map_pins ?? []) {
    const [x, y] = worldToScreen(pin.x, pin.y, vp);
    ctx.save();
    ctx.fillStyle = '#fde68a';
    ctx.strokeStyle = '#422006';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, 5, 0, 2 * Math.PI);
    ctx.stroke();
    ctx.fill();
    ctx.font = '600 12px system-ui, sans-serif';
    ctx.lineWidth = 3;
    ctx.lineJoin = 'round';
    ctx.strokeText(pin.name, x + 9, y + 4);
    ctx.fillText(pin.name, x + 9, y + 4);
    ctx.restore();
  }

  if (input.previewStart && !displayPose) {
    drawPin(ctx, vp, input.previewStart, 'S', '#0f766e', 7);
  }
  if (targetPoint) {
    drawTargetPin(ctx, targetPoint, vp, pulsePhase);
  }

  if (displayPose) {
    drawPlayerPose(ctx, displayPose, vp, gps, tilePx, pulsePhase);
  }

  // 右上角正北指北徽章。
  ctx.fillStyle = 'rgba(15, 23, 42, 0.65)';
  ctx.beginPath();
  ctx.arc(cssW - 14, 14, 9, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#f8fafc';
  ctx.font = 'bold 10px sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('N', cssW - 14, 14.5);

  ctx.restore();
  return vp;
}
