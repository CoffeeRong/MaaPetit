import { worldToScreen } from '@/island/minimapCanvas';
import type { ViewportTransform } from '@/island/minimapTypes';
import { siteState, siteColor, type PatrolLayer } from './patrol';

export function paintPatrol(ctx: CanvasRenderingContext2D, vp: ViewportTransform, layer: PatrolLayer, tile: number) {
  ctx.save();
  if (layer.area) {
    const [x, y, w, h] = layer.area;
    const [left, top] = worldToScreen(x, y, vp);
    ctx.fillStyle = 'rgba(14, 165, 233, .12)';
    ctx.fillRect(left, top, w * vp.scale, h * vp.scale);
    ctx.strokeStyle = '#0891b2';
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 3]);
    ctx.strokeRect(left, top, w * vp.scale, h * vp.scale);
    ctx.setLineDash([]);
  }
  if (layer.path?.length) {
    ctx.beginPath();
    for (const p of layer.path) ctx.lineTo(...worldToScreen(p.x, p.y, vp));
    ctx.strokeStyle = 'rgba(255,255,255,.85)';
    ctx.lineWidth = 4;
    ctx.stroke();
    ctx.strokeStyle = '#2563eb';
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = 'bold 11px system-ui';
  for (const site of layer.sites) {
    const [x, y] = worldToScreen(site.x, site.y, vp);
    const state = siteState(site, layer.receipt);
    const focus = site.id === layer.focused || state === 'current';
    const label = !!site.order && (focus || tile * vp.scale > 15 || layer.sites.length < 24);
    const r = label ? (site.order! > 99 ? 13 : 10) : focus ? 8 : 4.5;
    if (site.stand && focus) {
      const [sx, sy] = worldToScreen(site.stand.x, site.stand.y, vp);
      ctx.strokeStyle = '#0f172a';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.lineTo(x, y);
      ctx.stroke();
      ctx.fillStyle = 'white';
      ctx.fillRect(sx - 4, sy - 4, 8, 8);
      ctx.strokeRect(sx - 4, sy - 4, 8, 8);
    }
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = siteColor[state];
    ctx.fill();
    ctx.strokeStyle = focus ? '#fde047' : 'white';
    ctx.lineWidth = focus ? 3 : 1.5;
    ctx.stroke();
    if (label) {
      ctx.fillStyle = 'white';
      ctx.fillText(String(site.order), x, y);
    } else if (state === 'excluded') {
      ctx.beginPath();
      ctx.moveTo(x - 3, y + 3);
      ctx.lineTo(x + 3, y - 3);
      ctx.stroke();
    }
  }
  ctx.restore();
}
