import { neighbors } from '@/catalog/handbookNeighbors';
import { GIFT_REACTIONS, type GiftReaction } from '@/catalog/neighborGifts';
import type { FoundGifts, GiftKey, NeighborRecord } from './neighborRecordStore';
import { foundState, giftKey, metNeighbors } from './neighborProgress';

/** 进度条里的同名标签按友邻和反应分别计数。组合编号只在界面内使用，存档仍用原来的键。 */
export const preferenceGroups = neighbors.map(neighbor => {
  const entries = GIFT_REACTIONS.flatMap(reaction => neighbor.gifts[reaction].map(gift => {
    const key = giftKey(gift);
    return { reaction, gift, key, id: `${neighbor.id}:${reaction}:${key}` };
  }));
  return { neighbor, entries, ids: entries.map(entry => entry.id) };
});
export const preferenceIds = preferenceGroups.flatMap(group => group.ids);

/** Only the met neighbors in the current result contribute. An absent entry is not a locked preference. */
export function preferenceSummary(visible: readonly { id: string }[], met: ReadonlySet<string>, { found }: NeighborRecord) {
  const included = new Set(visible.filter(n => met.has(n.id)).map(n => n.id));
  let locked = 0, unknown = 0;
  for (const { neighbor, entries } of preferenceGroups) {
    if (!included.has(neighbor.id)) continue;
    for (const { reaction, gift } of entries) {
      const state = foundState(found[neighbor.id], reaction, gift);
      if (state === 'locked') locked++;
      if (state === 'unknown') unknown++;
    }
  }
  return { met: included.size, locked, unknown };
}

export function unlockedPreferences(met: ReadonlySet<string>, { found }: NeighborRecord) {
  const unlocked = new Set<string>();
  for (const { neighbor, entries } of preferenceGroups) {
    if (!met.has(neighbor.id)) continue;
    for (const { reaction, gift, id } of entries) {
      if (foundState(found[neighbor.id], reaction, gift) === 'found') unlocked.add(id);
    }
  }
  return unlocked;
}

interface Choice { marked: boolean; unmarked: boolean }
interface Change { reaction: GiftReaction; key: GiftKey; before: boolean | null; after: boolean }
export interface PreferenceEdit {
  id: string;
  ids: readonly string[];
  changes: Change[];
  choice?: { before: Choice; after: Choice };
}

/** 只改选中范围内的已知条目。先看改完会怎样推断结识状态，避免清空喜好误增或误删友邻。 */
export function preferenceEdit(
  record: NeighborRecord, marked: ReadonlySet<string>, unmarked: ReadonlySet<string>, ids: readonly string[], on: boolean,
): PreferenceEdit[] {
  const selected = new Set(ids);
  const met = metNeighbors(marked, record, unmarked).met!;
  const edits: PreferenceEdit[] = [];
  for (const { neighbor: { id }, entries, ids: group } of preferenceGroups) {
    const changes: Change[] = [];
    const next: FoundGifts = { ...record.found[id] };
    for (const entry of entries) {
      if (!selected.has(entry.id)) continue;
      const { reaction, key } = entry;
      const before = next[reaction]?.[key] ?? null;
      if (before === on) continue;
      changes.push({ reaction, key, before, after: on });
      next[reaction] = { ...next[reaction], [key]: on };
    }
    if (!changes.length && !(on && !met.has(id) && group.some(key => selected.has(key)))) continue;
    const edit: PreferenceEdit = { id, ids: group, changes };
    const desired = on || met.has(id);
    const predicted = metNeighbors(marked, { found: { [id]: next }, settled: record.settled }, unmarked).met!;
    if ((on && !met.has(id)) || predicted.has(id) !== desired) {
      edit.choice = {
        before: { marked: marked.has(id), unmarked: unmarked.has(id) },
        after: { marked: desired, unmarked: !desired },
      };
    }
    edits.push(edit);
  }
  return edits;
}

/** 撤销时只恢复仍是本次写入值的条目，保留之后的扫描或手动修改。 */
export function preferencePatch(edits: readonly PreferenceEdit[], record: NeighborRecord, undo: boolean) {
  type Patch = Partial<Record<GiftReaction, Record<GiftKey, boolean | null>>>;
  const found: Record<string, Patch> = {};
  for (const { id, changes } of edits) {
    for (const { reaction, key, before, after } of changes) {
      if (undo && record.found[id]?.[reaction]?.[key] !== after) continue;
      const row = found[id] ??= {};
      (row[reaction] ??= {})[key] = undo ? before : after;
    }
  }
  return found;
}
