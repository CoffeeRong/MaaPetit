import { worldToScreen } from './minimapCanvas';
import type { MinimapTreeItem, TreeMark, ViewportTransform } from './minimapTypes';
import type { Coordinate } from './islandRoute';

export type TreeMarks = Record<string, TreeMark>;

export function markTree(marks: TreeMarks, id: string, label?: TreeMark): TreeMarks {
  const next = { ...marks };
  if (label) next[id] = label;
  else delete next[id];
  return next;
}

export function pickTree(trees: MinimapTreeItem[], point: Coordinate, scale: number) {
  let distance = 12;
  let match: string | undefined;
  for (const tree of trees) {
    const d = Math.hypot(tree.x - point.x, tree.y - point.y) * scale;
    if (d < distance) { distance = d; match = tree.id; }
  }
  return match;
}

export function paintReview(ctx: CanvasRenderingContext2D, vp: ViewportTransform,
  trees: MinimapTreeItem[], marks: TreeMarks, selected?: string) {
  ctx.save();
  for (const tree of trees) {
    const [x, y] = worldToScreen(tree.x, tree.y, vp);
    const mark = marks[tree.id];
    const color = mark === 'ignore' ? '#dc2626' : (mark ?? tree.species) === 'fruit' ? '#ea860a' : '#008568';
    const size = mark ? 6 : 4;
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 1.5;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y, size, 0, 2 * Math.PI);
    ctx.fill();
    ctx.stroke();
    if (mark) {
      ctx.beginPath();
      ctx.moveTo(x - 3, y - (mark === 'ignore' ? 3 : 0));
      ctx.lineTo(x + (mark === 'ignore' ? 3 : -1), y + 3);
      if (mark === 'ignore') ctx.moveTo(x - 3, y + 3);
      ctx.lineTo(x + 3, y - 3);
      ctx.stroke();
    }
    if (tree.id === selected) {
      ctx.beginPath();
      ctx.arc(x, y, 11, 0, 2 * Math.PI);
      ctx.lineWidth = 5;
      ctx.stroke();
      ctx.strokeStyle = '#2563eb';
      ctx.lineWidth = 3;
      ctx.stroke();
    }
  }
  ctx.restore();
}
