import { neighborHandbook } from '@/catalog/handbookNeighbors';
import { shownMarks, tickTogether } from '@/records/marks/store';
import { preferenceEdit, preferencePatch, type PreferenceEdit } from '@/records/neighbors';
import { useNeighborRecord } from '@/records/neighbors/store';

function snapshot(key: string) {
  const marks = shownMarks(key);
  const { record } = useNeighborRecord.getState();
  if (!marks || record?.accountKey !== key) return null;
  return { record, marked: marks.of(neighborHandbook).marked, unmarked: marks.of(neighborHandbook.unmarked).marked };
}

/** 只改本次操作涉及的结识标记。撤销不覆盖随后手动改过的结识状态。 */
async function apply(key: string, edits: PreferenceEdit[], undo: boolean) {
  const now = snapshot(key);
  if (!now) return false;
  const found = preferencePatch(edits, now.record, undo);
  const choices = edits.filter(({ id, choice }) => choice && (!undo || (
    now.marked.has(id) === choice.after.marked && now.unmarked.has(id) === choice.after.unmarked
  )));
  const ticks = (reverse: boolean) => (['marked', 'unmarked'] as const).map(kind => {
    const add: string[] = [], remove: string[] = [];
    for (const { id, choice } of choices) {
      if (!choice || choice.before[kind] === choice.after[kind]) continue;
      (choice[reverse ? 'before' : 'after'][kind] ? add : remove).push(id);
    }
    return { handbook: kind === 'marked' ? neighborHandbook : neighborHandbook.unmarked, add, remove };
  });

  // 两份记录分别保存，第二步失败就还原第一步。即使中途切号也只写原账号。
  if (choices.length && !await tickTogether(ticks(undo), key)) return false;
  if (!Object.keys(found).length || await useNeighborRecord.getState().change({ found }, key)) return true;
  if (choices.length) await tickTogether(ticks(!undo), key);
  return false;
}

export async function markPreferences(ids: readonly string[], on: boolean, key: string) {
  const now = snapshot(key);
  if (!now) return null;
  const edits = preferenceEdit(now.record, now.marked, now.unmarked, ids, on);
  if (!await apply(key, edits, false)) return null;
  return { changed: edits.flatMap(edit => edit.ids), restore: () => apply(key, edits, true) };
}
