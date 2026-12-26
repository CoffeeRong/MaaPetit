import type { MinimapTreeItem } from './minimapTypes';

export function mapTrees(objects: { trees?: Record<string, unknown>[] }): MinimapTreeItem[] {
  return (objects?.trees ?? []).filter((tree) => !tree.removed).map((tree) => ({
    id: String(tree.id ?? ''),
    x: Number(tree.x),
    y: Number(tree.y),
    approach_x: Number(tree.approach_x ?? tree.x),
    approach_y: Number(tree.approach_y ?? tree.y),
    species: tree.species === 'fruit' ? 'fruit' as const : 'plain' as const,
    has_fruit_now: Boolean(tree.has_fruit_now),
    state: 'pending',
  })).filter(({ x, y }) => Number.isFinite(x) && Number.isFinite(y));
}
