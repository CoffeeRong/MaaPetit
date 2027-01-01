import { creatureHandbook, creatureRadiantHandbook } from '@/catalog/handbookCreatures';
import { changesFor, countMarked, marksOf, type Marked, type MarksRecord } from './handbookMarks';

/**
 * 岛上的生物收集了几种：只算生物图鉴里有的（同一种只算一次）。星海表里还有图鉴登记不了的条目
 * （如蓝洞屿、邂逅·黄昏海滨之屿的贝壳 42016、42015），算进去就永远收不全。不知道收集了哪些时 `caught` 是 null。
 */
export function caughtProgress(ids: readonly string[], caught: Marked): { caught: number | null; count: number } {
  const known = [...new Set(ids)].filter((id) => creatureHandbook.ids.has(id));
  return { caught: countMarked(caught, known), count: known.length };
}

/** A radiant catch also counts as collected. Its undo only removes the collection mark if this edit added it. */
export function radiantChange(record: MarksRecord, id: string) {
  const on = !marksOf(record, creatureRadiantHandbook).marked.has(id);
  const addCollection = on && !marksOf(record, creatureHandbook).marked.has(id);
  const change = (undo: boolean) => {
    const next = on !== undo;
    const tick = { add: next ? [id] : [], remove: next ? [] : [id] };
    return changesFor(record, { ticked: [
      { handbook: creatureRadiantHandbook, ...tick },
      ...(addCollection || (undo && next) ? [{ handbook: creatureHandbook, ...tick }] : []),
    ] }).changes;
  };
  return { on, change: change(false), undo: change(true) };
}
