import { matchesHandbookQuery } from '@/catalog/gameNames';
import { flag } from '@/catalog/handbookFilters';
import { footprintGroups, isSecret } from '@/catalog/footprints';
import { browse, limitChildren, oneOf, rowOf, type HandbookRow, type Selection } from '@/records/handbookFilters';
import { statuses, suggestions, type Order, type Row } from '@/records/footprints';

export const roads = [...new Set(footprintGroups.map(item => item.road))];
const children = { category: ['group'] };
const fields = footprintGroups.map(item => ({ category: [item.road], group: [item.group] }));

export function changeFootprintFilters(value: Selection, key: string) {
  return key === 'category' && value.tags.category?.include.length
    ? limitChildren(value, key, children, fields) : value;
}

export type CatalogOrder = 'default' | 'points' | 'luca';
export const catalogOrders: CatalogOrder[] = ['default', 'points', 'luca'];

// Only a current scan identifies the next or claimable tier. A catalog preview is explicitly the first tier.
export function cardReward({ status, reward, item }: Row) {
  if (status === 'progress' || status === 'ready') {
    return reward && { kind: status === 'progress' ? 'nextStage' : 'ready', level: reward };
  }
  if (status === 'hidden' || status === 'gated' || status === 'unknown') {
    return { kind: 'firstStage', level: item.tiers[0] };
  }
}

export function totalReward(row: Row) {
  return row.item.tiers.reduce((sum, level) => ({
    points: sum.points + level.footprints, luca: sum.luca + level.luca,
  }), { points: 0, luca: 0 });
}

function tags(row: Row, nextStage: boolean): HandbookRow<Row> {
  const { item, status, reward } = row;
  const rewards = nextStage ? (reward ? [reward] : []) : item.tiers;
  return {
    item: row,
    gifts: {},
    tags: {
      category: [item.road], group: [item.group], status: [status],
      secret: flag(isSecret(item)), steps: [String(item.tiers.length)],
      points: [...new Set(rewards.map(level => String(level.footprints)))],
      luca: [...new Set(rewards.map(level => String(level.luca)))],
    },
  };
}

/** Keep one candidate pool so changing the status never loses the current search, path or group. */
export function browseFootprints(rows: Row[], selection: Selection, query: string, reveal: boolean) {
  const status = oneOf(selection, 'status');
  const progress = status === 'progress';
  const text = query.trim();
  const explicit = !!text || rowOf(selection, 'secret').include.length > 0 || status === 'hidden';
  const matches = ({ item }: Row) => !text || matchesHandbookQuery(text, item.title, item.metric, item.group, item.road);
  const tagged = rows.map(row => tags(row, progress && row.status === 'progress'));
  // 折叠只影响卡片，分类和状态始终按完整目录交叉计数。
  const result = browse(tagged, selection, matches, children);
  const foldable = (row: Row) => !row.card && isSecret(row.item);
  const canReveal = !explicit && result.found.some(foldable);
  const found = canReveal && !reveal ? result.found.filter(row => !foldable(row)) : result.found;
  const folded = result.found.length - found.length;
  const selected = rowOf(selection, 'status');
  // 候选键来自全部记录。未扫到的进度不能当成零，已选标签始终可以取消。
  const known = result.counts.status;
  const options = statuses.filter(id => known.has(id) || selected.include.includes(id) || selected.exclude.includes(id)
    || (!known.has('unknown') && (id === 'progress' || id === 'stamped' || id === 'hidden')));
  if (!progress && (selection.tags.points || selection.tags.luca)) {
    // Preview the next-stage reward filters when offering the In progress chip.
    const next = browse(rows.map(row => tags(row, true)), selection, matches, children);
    result.counts.status?.set('progress', next.counts.status?.get('progress') ?? 0);
  }
  // The general pool also contains completed cards. Only include rewards from
  // ongoing stages in the progress menus, without losing active exclusions.
  const stageOptions = (key: 'points' | 'luca') => {
    const choice = rowOf(selection, key);
    const values = tagged.flatMap(row => row.item.status === 'progress' ? row.tags[key] ?? [] : []);
    return [...new Set([...values, ...choice.include, ...choice.exclude])].sort((a, b) => Number(a) - Number(b));
  };
  return { ...result, found, folded, canReveal, progress, statuses: options,
    points: progress ? stageOptions('points') : undefined,
    luca: progress ? stageOptions('luca') : undefined,
  };
}

export function catalogRows(rows: Row[], order: CatalogOrder) {
  if (order === 'default') return rows;
  return [...rows].sort((a, b) => totalReward(b)[order] - totalReward(a)[order]);
}

export function footprintView(result: ReturnType<typeof browseFootprints>, order: Order, catalogOrder: CatalogOrder) {
  if (result.progress) return suggestions(result.found, order);
  return { items: catalogRows(result.found, catalogOrder), rewards: null };
}
