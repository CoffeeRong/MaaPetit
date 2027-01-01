import { useCallback, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ListChecks, Undo2 } from 'lucide-react';
import clsx from 'clsx';
import type { Marked, MarkId } from '@/records/marks';

type Change<Id extends MarkId> = {
  accountKey: string;
  group: readonly Id[];
  changed: readonly Id[];
  on: boolean;
  restore?: () => Promise<boolean>;
};

/** A group owns its undo button. Unrelated groups keep theirs when another group changes. */
export function useProgressBatch<Id extends MarkId>(
  accountKey: string | undefined,
  marked: Marked<Id>,
  save: (ids: readonly Id[], on: boolean, key: string) => Promise<readonly Id[] | { changed: readonly Id[]; restore: () => Promise<boolean> } | null>,
  hint?: string,
) {
  const [changes, setChanges] = useState<Change<Id>[]>([]);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  // The workbench stays mounted. An operation that finishes after close must not bring its undo back.
  const session = useRef(0);
  const clearUndo = useCallback(() => {
    session.current++;
    setChanges(list => list.length ? [] : list);
  }, []);

  function previous(ids: readonly Id[]) {
    return changes.find(item => item.accountKey === accountKey && item.group.length === ids.length &&
      item.group.every((id, index) => ids[index] === id));
  }

  async function apply(ids: readonly Id[], on: boolean) {
    if (pending.current || !marked || !ids.length || accountKey === undefined) return;
    const started = session.current;
    const undo = previous(ids);
    pending.current = true;
    setBusy(true);
    try {
      const result = undo?.restore
        ? (await undo.restore() ? undo.changed : null)
        : await save(undo ? undo.changed : ids, undo ? !undo.on : on, accountKey);
      if (result === null || session.current !== started) return;
      const { changed, restore } = 'changed' in result ? result : { changed: result, restore: undefined };
      if (undo) {
        setChanges(list => list.filter(entry => entry !== undo));
      } else if (changed.length) {
        const touched = new Set(changed);
        // The same item may appear in a category and a set. Never undo a newer edit through an old group.
        setChanges(list => [
          ...list.filter(entry => entry.accountKey !== accountKey || !entry.changed.some(id => touched.has(id))),
          { accountKey, group: ids, changed, on, restore },
        ]);
      }
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return { accountKey, hint, clearUndo, disabled: busy || !marked || accountKey === undefined, previous, apply };
}

export type ProgressBatch<Id extends MarkId> = ReturnType<typeof useProgressBatch<Id>>;

/** The control never moves. Both buttons undo while the arrow is visible. */
export function ProgressBatchButton<Id extends MarkId>({ batch, ids, label, variant = 'button', selectLabel }: {
  batch: ProgressBatch<Id>;
  ids: readonly Id[];
  label: string;
  variant?: 'button' | 'row' | 'all';
  selectLabel?: string;
}) {
  const { t } = useTranslation();
  const last = batch.previous(ids);
  const row = variant === 'row';
  const undo = last && t(last.on ? 'handbook.undoSelection' : 'handbook.undoClear');
  const action = undo ?? batch.hint ?? t('handbook.progressBatchHint');
  const title = selectLabel ?? (variant === 'all' ? t('handbook.wholeBook') : label);
  const Icon = last ? Undo2 : ListChecks;
  return (
    <button type="button" data-progress-batch={label} data-progress-all={variant === 'all' || undefined}
      data-batch-action={last ? 'undo' : 'select'} disabled={batch.disabled || !ids.length}
      aria-label={label + ' · ' + action} data-mp-tooltip={row ? label + ' · ' + action : action}
      className={clsx(
        row ? 'group absolute inset-0 flex items-center rounded-md text-left hover:bg-accent/5 focus-visible:outline-accent'
          : 'mp-btn mp-btn-sm shrink-0',
        last && 'text-accent',
      )}
      onClick={() => void batch.apply(ids, true)}
      onContextMenu={event => {
        event.preventDefault();
        event.stopPropagation();
        if (!event.currentTarget.disabled) void batch.apply(ids, false);
      }}>
      {row ? (
        <span className={clsx('grid size-8 place-items-center rounded-lg bg-bg-panel text-accent',
          !last && 'invisible group-hover:visible group-focus-visible:visible')}>
          <Icon size={17} />
        </span>
      ) : (
        <>
          <Icon size={15} />
          <span className="grid justify-items-center">
            <span className="col-start-1 row-start-1">{last ? t('handbook.batchUndo') : title}</span>
            <span aria-hidden="true" data-width={last ? title : t('handbook.batchUndo')}
              className="invisible col-start-1 row-start-1 before:content-[attr(data-width)]" />
          </span>
        </>
      )}
    </button>
  );
}
