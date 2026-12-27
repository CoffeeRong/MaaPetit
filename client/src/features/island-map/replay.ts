import { worldToScreen } from '@/island/minimapCanvas';
import type { ViewportTransform } from '@/island/minimapTypes';

export const replayColors = {
  turn: '#f97316', arrival: '#0d9488',
  plan: '#2563eb', prediction: '#16a34a', fix: '#facc15', collision: '#ef4444', replan: '#9333ea',
};

type Vertex = [number, number];
type ReplayEvent =
  | { at: number; kind: 'plan' | 'replan'; path: Vertex[] }
  | { at: number; kind: 'fix' | 'failure' | 'collision' | 'turn' | 'arrival'; point: Vertex };

export interface ReplayData {
  elapsedMs: number;
  truncated: boolean;
  positions: [number, number, number][];
  events: ReplayEvent[];
}

export type ReplayFrame = { data: ReplayData; cursor: number };

export function validReplay(data: ReplayData) {
  const valid = (pt: number[], size: number) =>
    Array.isArray(pt) && pt.length === size && pt.every(Number.isFinite);
  return data && Number.isFinite(data.elapsedMs) && data.elapsedMs >= 0
    && Array.isArray(data.positions) && data.positions.length <= 8192
    && data.positions.every((p) => valid(p, 3) && p[0] >= 0 && p[0] <= data.elapsedMs)
    && Array.isArray(data.events) && data.events.length <= 8192
    && data.events.every((e) => e && Number.isFinite(e.at) && e.at >= 0 && e.at <= data.elapsedMs
      && ('path' in e ? ['plan', 'replan'].includes(e.kind) && Array.isArray(e.path)
        && e.path.every((p) => valid(p, 2)) : ['fix', 'collision', 'failure', 'turn', 'arrival'].includes(e.kind) && valid(e.point, 2)));
}

export function frameAt({ data, cursor }: ReplayFrame) {
  return {
    events: data.events.filter((event) => event.at <= cursor),
    trail: data.positions.filter(([t]) => t <= cursor).map(([, x, y]): Vertex => [x, y]),
  };
}

export function paintReplay(ctx: CanvasRenderingContext2D, view: ViewportTransform, tile: number, frame: ReplayFrame) {
  const { events, trail } = frameAt(frame);
  const point = ([x, y]: Vertex) => worldToScreen((x + 0.5) * tile, (y + 0.5) * tile, view);
  function stroke(points: Vertex[], color: string, dashed = false) {
    if (!points.length) return;
    ctx.beginPath();
    ctx.moveTo(...point(points[0]));
    for (const p of points.slice(1)) ctx.lineTo(...point(p));
    ctx.lineWidth = 3;
    ctx.lineJoin = 'round';
    ctx.setLineDash(dashed ? [5, 4] : []);
    ctx.strokeStyle = color;
    ctx.stroke();
    ctx.setLineDash([]);
  }
  function dot(v: Vertex, color: string, radius: number) {
    ctx.beginPath();
    ctx.arc(...point(v), radius, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 1.4;
    ctx.strokeStyle = '#172033';
    ctx.stroke();
  }
  ctx.save();
  const plans = events.filter((event) => 'path' in event);
  for (const plan of plans) {
    ctx.globalAlpha = plan === plans[plans.length - 1] || plan.kind === 'plan' ? 0.9 : 0.32;
    stroke(plan.path, replayColors[plan.kind], plan.kind === 'replan');
  }
  ctx.globalAlpha = 1;
  stroke(trail, replayColors.prediction);
  if (trail.length) dot(trail[trail.length - 1], '#fff', 6);
  for (const e of events) {
    if ('point' in e) {
      const kind = e.kind === 'failure' ? 'collision' : e.kind;
      dot(e.point, replayColors[kind], kind === 'turn' ? 3 : kind === 'fix' ? 4 : 6);
    }
  }
  ctx.restore();
}
