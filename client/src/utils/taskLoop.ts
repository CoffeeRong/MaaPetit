import type { TaskRunStatus } from '@/stores/types';
import type { SavedTask } from '@/types/config';
import type { SelectedTask } from '@/types/interface';

export const MAX_LOOP_COPIES = 200;
export const maxRounds = (size: number) => 1 + Math.floor(MAX_LOOP_COPIES / Math.max(1, size));

export function validRounds(rounds: number, size: number) {
  return Number.isInteger(rounds) && rounds >= 2 && rounds <= maxRounds(size);
}

export type LoopTarget = NonNullable<SelectedTask['loop']>;

export function insertTask(tasks: SelectedTask[], task: SelectedTask, target?: LoopTarget) {
  if (!target) return [...tasks, task];
  const members = tasks.filter(t => t.loop?.id === target.id);
  const loop = members[0]?.loop ?? target;
  if (!validRounds(loop.rounds, members.length + 1)) return tasks;
  const at = members.length ? tasks.indexOf(members[members.length - 1]) + 1 : tasks.length;
  return [...tasks.slice(0, at), { ...task, loop }, ...tasks.slice(at)];
}

export type DropSlot = { index: number; loop?: LoopTarget };
export type DragSource = { taskId: string } | { loopId: string };

// A slot is a boundary in the original queue. At the edge of a loop, the
// same boundary can mean either "last child" or "next top-level task".
export function dropInQueue(tasks: SelectedTask[], source: DragSource, slot: DropSlot) {
  const { index, loop } = slot;
  if (!Number.isInteger(index) || index < 0 || index > tasks.length) return tasks;
  const whole = 'loopId' in source;
  if (whole && loop) return tasks;
  const moving = tasks.filter(t => whole ? t.loop?.id === source.loopId : t.id === source.taskId);
  if (!moving.length) return tasks;
  const removed = new Set(moving);
  const rest = tasks.filter(t => !removed.has(t));
  const at = index - tasks.slice(0, index).filter(t => removed.has(t)).length;
  const left = rest[at - 1]?.loop?.id;
  const right = rest[at]?.loop?.id;
  if (left && left === right && left !== loop?.id) return tasks;
  if (loop) {
    const members = rest.filter(t => t.loop?.id === loop.id);
    if (members.length && left !== loop.id && right !== loop.id) return tasks;
    if (!validRounds(loop.rounds, members.length + 1)) return tasks;
  }
  const rows = whole ? moving : [{ ...moving[0], loop }];
  return [...rest.slice(0, at), ...rows, ...rest.slice(at)];
}

export function groupRows<T extends Pick<SelectedTask, 'loop'>>(tasks: readonly T[]) {
  const groups: T[][] = [];
  for (const task of tasks) {
    const prev = groups[groups.length - 1];
    if (task.loop?.id && prev && prev[0].loop?.id === task.loop.id) prev.push(task);
    else groups.push([task]);
  }
  return groups;
}

// Saved groups must be contiguous and agree on one repeat count.
export function validLoopGroups(tasks: readonly Pick<SelectedTask, 'loop'>[]) {
  const seen = new Set<string>();
  for (const rows of groupRows(tasks)) {
    const loop = rows[0].loop;
    if (!loop) continue;
    const { id, rounds } = loop;
    if (!id || seen.has(id) || !validRounds(rounds, rows.length)) return false;
    if (rows.some(row => row.loop?.rounds !== rounds)) return false;
    seen.add(id);
  }
  return true;
}

export function setLoop(tasks: SelectedTask[], rows: SelectedTask[], id: string, rounds: number) {
  if (!rows.length || (rounds !== 1 && !validRounds(rounds, rows.length))) return tasks;
  const ids = new Set(rows.map(row => row.id));
  return tasks.map(task => ids.has(task.id) ? { ...task, loop: rounds === 1 ? undefined : { id, rounds } } : task);
}

// The daemon compiles saved tasks in order and requires a distinct stable ID for each occurrence.
type QueueRow = SelectedTask & { loopSource?: string };
export function materializeLoops(tasks: SelectedTask[], clone = (task: SelectedTask) => task): QueueRow[] {
  const result: QueueRow[] = [];
  for (const rows of groupRows(tasks)) {
    result.push(...rows);
    const count = rows[0].loop?.rounds ?? 1;
    if (!validRounds(count, rows.length)) continue;
    for (let round = 2; round <= count; round++) {
      for (const task of rows) {
        result.push({ ...clone(task), id: task.id + '~loop' + round, loop: undefined,
          loopSource: task.id, expanded: false });
      }
    }
  }
  return result;
}

// Compare persisted values as JSON, without depending on the host's key order.
function sameValues(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  if (Array.isArray(a)) {
    return Array.isArray(b) && a.length === b.length && a.every((item, i) => sameValues(item, b[i]));
  }
  if (Array.isArray(b) || Object.keys(a).length !== Object.keys(b).length) return false;
  return Object.entries(a).every(([key, value]) =>
    Object.prototype.hasOwnProperty.call(b, key) && sameValues(value, (b as Record<string, unknown>)[key]));
}

function matchesCopy(source: SavedTask, copy: SavedTask | undefined, round: number) {
  return copy?.id === source.id + '~loop' + round && !copy.loop &&
    (copy.loopSource === undefined || copy.loopSource === source.id) &&
    copy.taskName === source.taskName && copy.customName === source.customName &&
    copy.enabled === source.enabled && sameValues(copy.enabledByController, source.enabledByController) &&
    sameValues(copy.optionValues, source.optionValues);
}

export function restoreLoopRows(tasks: SavedTask[]) {
  // Older web daemons retain IDs but discard loop metadata. Count all copies
  // first so a changed or missing row cannot turn a prefix into a shorter loop.
  const copies = new Map<string, number>();
  const sizes = new Map<string, number>();
  const positions = new Map<string, number>();
  const duplicates = new Set<string>();
  tasks.forEach((row, i) => {
    if (positions.has(row.id)) duplicates.add(row.id);
    positions.set(row.id, i);
    if (row.loop) sizes.set(row.loop.id, (sizes.get(row.loop.id) ?? 0) + 1);
    const source = row.id.match(/^(.+)~loop\d+$/)?.[1];
    if (source) copies.set(source, (copies.get(source) ?? 0) + 1);
  });

  const restored: SavedTask[] = [];
  const used = new Set<string>();
  for (let i = 0; i < tasks.length;) {
    const first = tasks[i];
    const end = positions.get(first.id + '~loop2') ?? i;
    const rounds = first.loop?.rounds ?? (copies.get(first.id) ?? 0) + 1;
    const id = first.loop?.id ?? 'loop-' + first.id;
    const size = end - i;
    if (size > 0 && id && !used.has(id) && validRounds(rounds, size) &&
        (first.loop ? sizes.get(id) === size : !sizes.has(id))) {
      const originals = tasks.slice(i, end);
      const complete = originals.every((source, offset) => {
        if (source.loopSource || duplicates.has(source.id) || copies.get(source.id) !== rounds - 1 ||
            source.loop?.id !== first.loop?.id || source.loop?.rounds !== first.loop?.rounds) return false;
        for (let round = 2; round <= rounds; round++) {
          const copy = tasks[i + size * (round - 1) + offset];
          if (!matchesCopy(source, copy, round) || duplicates.has(copy.id)) return false;
        }
        return true;
      });
      if (complete) {
        used.add(id);
        for (const source of originals) restored.push({ ...source, loop: { id, rounds } });
        i += size * rounds;
        continue;
      }
    }
    // Preserve every independent row but never execute a stale declaration.
    const { loop, loopSource, ...plain } = first;
    restored.push(plain);
    i++;
  }
  return restored;
}

// Keyboard and context-menu moves use the destination row's parent.
export function moveLoopRows(tasks: SelectedTask[], from: number, to: number) {
  if (!tasks[from] || !tasks[to] || from === to) return tasks;
  return dropInQueue(tasks, {taskId: tasks[from].id}, {
    index: to + (from < to ? 1 : 0), loop: tasks[to].loop,
  });
}

// The host registers pending IDs for the submitted run, including single-step
// and start-here runs. Before the first update, preview the enabled queue.
export function loopRunProgress(tasks: SelectedTask[], states: Record<string, TaskRunStatus> = {}) {
  const queue = materializeLoops(tasks);
  const submitted = queue.filter(row => states[row.id] && states[row.id] !== 'idle');
  const active = submitted.length ? submitted : queue.filter(row =>
    row.runOnce ? !row.loopSource : row.enabled);
  const total = Math.max(active.length, 1);
  const completed = active.filter(row =>
    states[row.id] === 'succeeded' || states[row.id] === 'failed').length;
  const running = submitted.find(row => states[row.id] === 'running');
  return {
    currentIndex: Math.min(completed + 1, total), completed, total,
    runningId: running?.loopSource ?? running?.id,
  };
}

export function loopStatus(task: SelectedTask, states?: Record<string, TaskRunStatus>): TaskRunStatus {
  const first = states?.[task.id] ?? 'idle';
  if (!states || !task.loop || task.loop.rounds > MAX_LOOP_COPIES + 1) return first;
  const all = new Set([first]);
  for (let i = 2; i <= task.loop.rounds; i++) all.add(states[task.id + '~loop' + i] ?? 'idle');
  for (const status of ['running', 'failed', 'pending', 'succeeded'] as const) {
    if (all.has(status)) return status;
  }
  return 'idle';
}
