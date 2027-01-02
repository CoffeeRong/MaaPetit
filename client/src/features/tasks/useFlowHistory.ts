import { useEffect, useEffectEvent, useLayoutEffect, useMemo, useState } from 'react';
import type { Instance } from '@/types/interface';
import type { LoopTarget } from '@/utils/taskLoop';

export type FlowEdit = Pick<Instance, 'selectedTasks' | 'preActions'> & {
  drafts: LoopTarget[];
  selectedId: string | null;
};

function signature(edit: FlowEdit) {
  // Selection, disclosure and scroll changes should not consume an undo.
  return JSON.stringify([
    edit.selectedTasks.map(({ expanded, collapsedOptions, ...task }) => task),
    edit.preActions ?? [],
    edit.drafts,
  ]);
}

export class FlowHistory {
  private past: FlowEdit[] = [];
  private future: FlowEdit[] = [];
  private current?: FlowEdit;
  private key?: string;

  record(next: FlowEdit) {
    const current = this.current;
    if (current && current.selectedTasks === next.selectedTasks &&
        current.preActions === next.preActions && current.drafts === next.drafts) {
      this.current = next;
      return;
    }
    const key = signature(next);
    if (this.current && this.key !== key) {
      this.past.push(this.current);
      if (this.past.length > 50) this.past.shift();
      this.future = [];
    }
    this.current = next;
    this.key = key;
  }

  get canUndo() { return this.past.length > 0; }
  get canRedo() { return this.future.length > 0; }

  move(redo: boolean) {
    const target = (redo ? this.future : this.past).pop();
    if (!target || !this.current) return;
    (redo ? this.past : this.future).push(this.current);
    this.current = target;
    this.key = signature(target);
    return target;
  }
}

export function useFlowHistory(scope: string, edit: FlowEdit, restore: (target: FlowEdit) => void) {
  const history = useMemo(() => new FlowHistory(), [scope]);
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);
  useLayoutEffect(() => {
    if (scope) history.record(edit);
    setCanUndo(history.canUndo);
    setCanRedo(history.canRedo);
  }, [history, scope, edit]);

  function move(redo = false) {
    if (!scope) return;
    const next = history.move(redo);
    if (next) restore(next);
  }

  const moveFromKey = useEffectEvent(move);
  useEffect(() => {
    if (!scope) return;
    function handleKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.altKey ||
          !(event.ctrlKey || event.metaKey)) return;
      const key = event.key.toLowerCase();
      if (key !== 'z' && key !== 'y') return;
      if (event.target instanceof Element && event.target.closest(
        'input,textarea,select,[contenteditable="true"],[role="textbox"]',
      )) return;
      if (document.querySelector('[aria-modal="true"], dialog[open], [role="listbox"]')) return;
      const redo = key === 'y' || event.shiftKey;
      if (!(redo ? history.canRedo : history.canUndo)) return;
      event.preventDefault();
      moveFromKey(redo);
    }
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [scope, history]);
  return { undo: () => move(), redo: () => move(true), canUndo, canRedo };
}
