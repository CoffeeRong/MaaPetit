import { createContext, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, GripVertical, Minus, Plus, Repeat2, Ungroup, X } from 'lucide-react';
import {
  closestCenter, DndContext, DragOverlay, pointerWithin, useDraggable, useDroppable,
  type CollisionDetection, type DndContextProps, type DragEndEvent,
} from '@dnd-kit/core';
import { SortableContext } from '@dnd-kit/sortable';
import { toast } from 'sonner';
import { getInterfaceLangKey } from '@/i18n';
import { useAppStore } from '@/stores/appStore';
import { generateId } from '@/utils/generateId';
import type { Instance, SelectedTask } from '@/types/interface';
import {
  dropInQueue, groupRows, maxRounds, moveLoopRows, setLoop,
  type DropSlot, type LoopTarget,
} from '@/utils/taskLoop';

export const LoopContext = createContext<{
  target: LoopTarget | null;
  drafts: LoopTarget[];
  openLoop: (target: LoopTarget | null) => void;
  editDraft: (loop: LoopTarget) => void;
}>({ target: null, drafts: [], openLoop: () => {}, editDraft: () => {} });

export function LoopCatalog({ onCreate }: { onCreate: (loop: LoopTarget) => void }) {
  const { t } = useTranslation();
  return (
    <button type="button" aria-label={t('taskLoop.apply')}
      className="flex min-h-[44px] items-center gap-2.5 rounded-md px-3 text-reading font-medium hover:bg-bg-hover"
      onClick={() => onCreate({ id: generateId(), rounds: 2 })}>
      <Repeat2 className="mx-1 size-5 text-accent" />
      <span className="flex-1 text-left text-text-primary">{t('taskLoop.label')}</span>
      <Plus size={16} className="text-accent" />
    </button>
  );
}

// Slots overlap only at block boundaries. Prefer the outer slots on the left
// rail and at the block edges. The pointer, not the dragged card's center,
// determines which side of a boundary is selected.
const hitTest: CollisionDetection = args => {
  if (!args.pointerCoordinates) {
    return closestCenter({ ...args, droppableContainers: args.droppableContainers.filter(c => c.data.current?.sortable) });
  }
  const block = !!args.active.data.current?.loopId;
  const matches = pointerWithin(args).filter(hit => {
    const data = hit.data?.droppableContainer.data.current;
    return data?.slot && (block ? data.level === 'block' : data.level !== 'block');
  });
  return matches.sort((a, b) => b.data?.droppableContainer.data.current.priority -
    a.data?.droppableContainer.data.current.priority).slice(0, 1);
};

type ZoneProps = DropSlot & {
  area: string;
  end?: boolean;
  level?: 'row' | 'edge' | 'block';
  rail?: boolean;
};

function Zone({ index, loop, area, end, rail, level = 'row' }: ZoneProps) {
  const id = useId();
  const { setNodeRef, isOver } = useDroppable({
    id, data: { slot: { index, loop }, level, priority: level === 'edge' ? 1 : 0 },
  });
  const inset = loop ? '-ml-3' : '';
  return <div ref={setNodeRef} aria-hidden className={'pointer-events-none absolute ' + area + ' ' + inset}>
    {isOver && <span className={'absolute z-30 h-[3px] rounded-full bg-accent ' +
      (rail ? 'left-2 w-[100cqw]' : loop ? 'left-3 right-0' : 'inset-x-0') +
      (end ? ' bottom-0' : ' top-0')} />}
  </div>;
}

function Row({ task, index, children }: { task: SelectedTask; index: number; children: ReactNode }) {
  return <div className="relative py-0.5" data-queue-row={task.id}>
    {children}
    <Zone index={index} loop={task.loop} area="inset-x-0 top-0 h-1/2" />
    <Zone index={index + 1} loop={task.loop} area="inset-x-0 bottom-0 h-1/2" end />
    {!task.loop && <>
      <Zone index={index} area="inset-x-0 top-0 h-1/2" level="block" />
      <Zone index={index + 1} area="inset-x-0 bottom-0 h-1/2" level="block" end />
    </>}
  </div>;
}

function Rounds({ count, size, onChange, disabled }: {
  count: number; size: number; onChange: (n: number) => void; disabled: boolean;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  const limit = maxRounds(size);
  const label = t('taskLoop.rounds');
  const button = 'rounded p-1 hover:bg-bg-hover disabled:opacity-30';
  return <div className="flex items-center gap-0.5">
    <button type="button" className={button} disabled={disabled || count <= 2}
      aria-label={label + ' −'} onClick={() => onChange(count - 1)}><Minus size={14} /></button>
    <input aria-label={label} inputMode="numeric" type="text" maxLength={3}
      disabled={disabled} value={draft ?? String(count)} title={label + ' (2–' + limit + ')'}
      className="w-10 rounded border border-border bg-bg-elevated py-0.5 text-center tabular-nums focus:border-accent"
      onFocus={e => e.currentTarget.select()}
      onChange={e => { if (/^[0-9]*$/.test(e.target.value)) setDraft(e.target.value); }}
      onKeyDown={e => {
        e.stopPropagation();
        if (e.key === 'Escape') { setDraft(null); e.currentTarget.value = String(count); e.currentTarget.blur(); }
        if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); }
      }}
      onBlur={e => {
        const raw = e.currentTarget.value;
        setDraft(null);
        if (raw && Number(raw) !== count) onChange(Math.min(limit, Math.max(2, Number(raw))));
      }} />
    <button type="button" className={button} disabled={disabled || count >= limit}
      aria-label={label + ' +'} onClick={() => onChange(count + 1)}><Plus size={14} /></button>
  </div>;
}

type RowsProps = { tasks: SelectedTask[]; instance: Instance; children: (task: SelectedTask) => ReactNode };

function Loop({ instance, tasks, loop, children }: RowsProps & { loop: LoopTarget }) {
  const { t } = useTranslation();
  const { target, openLoop, editDraft } = useContext(LoopContext);
  const active = target?.id === loop.id;
  const [closed, setClosed] = useState(false);
  const ref = useRef<HTMLElement>(null);
  const empty = !tasks.length;
  const first = empty ? instance.selectedTasks.length : instance.selectedTasks.indexOf(tasks[0]);
  const last = empty ? first : instance.selectedTasks.indexOf(tasks[tasks.length - 1]) + 1;
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: 'loop:' + loop.id, data: { loopId: loop.id }, disabled: instance.isRunning || empty,
  });
  useEffect(() => {
    if (active) {
      setClosed(false);
      ref.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [active]);
  function change(rounds: number) {
    const state = useAppStore.getState();
    const live = state.instances.find(i => i.id === instance.id);
    if (!live || live.isRunning) return;
    const rows = live.selectedTasks.filter(task => task.loop?.id === loop.id);
    if (!rows.length) editDraft({ id: loop.id, rounds });
    else state.updateInstance(instance.id, { selectedTasks: setLoop(live.selectedTasks, rows, loop.id, rounds) });
  }
  const remove = empty ? t('common.cancel') : t('taskLoop.remove');
  return (
    <section ref={ref} data-adding-loop={active || undefined} data-queue-loop={loop.id}
      className={'relative min-w-0 rounded-lg py-1.5 [container-type:inline-size] ' +
        (isDragging ? 'opacity-40' : active ? 'bg-accent/5' : '')}>
      <div className="relative flex items-center gap-1 px-1 py-1 text-sm text-accent">
        <button type="button" ref={setNodeRef} {...attributes} {...listeners}
          className="flex min-w-0 flex-1 cursor-grab touch-none items-center gap-1 rounded py-1 hover:bg-bg-hover"
          onClick={() => !empty && setClosed(!closed)} aria-expanded={!closed}>
          {!empty && <GripVertical size={14} className="text-text-muted" />}
          <ChevronDown size={14} className={closed ? '-rotate-90' : ''} />
          <span className="truncate font-medium">{t('taskLoop.label')}</span>
        </button>
        <Rounds count={loop.rounds} size={tasks.length} onChange={change} disabled={instance.isRunning} />
        <button type="button" title={remove} aria-label={remove} disabled={instance.isRunning}
          className="rounded p-1 text-text-secondary hover:bg-bg-hover" onClick={() => change(1)}>
          {empty ? <X size={15} /> : <Ungroup size={15} />}
        </button>
        <Zone index={last} loop={loop} area="inset-y-0 left-6 right-0" end />
      </div>
      <div hidden={closed} className="ml-3 border-l-2 border-accent/35 pl-2.5">
        {tasks.map(task => <Row key={task.id} task={task} index={instance.selectedTasks.indexOf(task)}>
          {children(task)}
        </Row>)}
        {!instance.isRunning && <div className="relative">
          <button type="button" onClick={() => openLoop(loop)}
            className="flex w-full items-center gap-1 rounded px-2 py-1.5 text-body text-text-secondary hover:bg-bg-hover hover:text-accent">
            <Plus size={14} />{empty ? t('taskLoop.pick') : t('taskLoop.into')}
          </button>
          <Zone index={last} loop={loop} area="inset-0" />
        </div>}
      </div>
      <Zone index={first} area="inset-x-0 top-0 h-2" level="edge" />
      <Zone index={last} area="inset-x-0 bottom-0 h-2" level="edge" end />
      <Zone index={first} rail area="-left-2 top-0 w-[22px] h-1/2" level="edge" />
      <Zone index={last} rail area="-left-2 bottom-0 w-[22px] h-1/2" level="edge" end />
      <Zone index={first} area="inset-x-0 top-0 h-1/2" level="block" />
      <Zone index={last} area="inset-x-0 bottom-0 h-1/2" level="block" end />
    </section>
  );
}

export function LoopRows({ tasks, instance, children, sensors }: RowsProps & { sensors: DndContextProps['sensors'] }) {
  const { drafts, editDraft } = useContext(LoopContext);
  const { t } = useTranslation();
  const [label, setLabel] = useState('');
  function drop({ active, over }: DragEndEvent) {
    setLabel('');
    const state = useAppStore.getState();
    const live = state.instances.find(i => i.id === instance.id);
    if (!live || live.isRunning || !over || live.selectedTasks !== instance.selectedTasks) return;
    const queue = live.selectedTasks;
    const slot = over.data.current?.slot as DropSlot | undefined;
    const loopId = active.data.current?.loopId;
    const taskId = String(active.id);
    const next = slot ? dropInQueue(queue, loopId ? { loopId } : { taskId }, slot)
      : moveLoopRows(queue, queue.findIndex(task => task.id === taskId), queue.findIndex(task => task.id === over.id));
    if (slot?.loop && next === queue) toast.info(t('taskLoop.invalid'));
    if (next !== queue) {
      const oldLoop = queue.find(task => task.id === taskId)?.loop;
      if (oldLoop && !next.some(task => task.loop?.id === oldLoop.id)) editDraft(oldLoop);
      state.updateInstance(instance.id, { selectedTasks: next });
    }
  }
  return <DndContext sensors={sensors} collisionDetection={hitTest} onDragEnd={drop}
    onDragCancel={() => setLabel('')} onDragStart={({ active }) => {
      const state = useAppStore.getState();
      const task = tasks.find(item => item.id === active.id);
      const def = state.projectInterface?.task.find(item => item.name === task?.taskName);
      setLabel(task ? task.customName || state.resolveI18nText(def?.label, getInterfaceLangKey(state.language)) ||
        task.taskName : t('taskLoop.label'));
    }}>
    <SortableContext items={tasks.map(t => t.id)} strategy={() => null}>
      <div className="relative min-w-0">
        {groupRows(tasks).map(rows => rows[0].loop
          ? <Loop key={rows[0].loop.id} instance={instance} tasks={rows} loop={rows[0].loop}>{children}</Loop>
          : <Row key={rows[0].id} task={rows[0]} index={instance.selectedTasks.indexOf(rows[0])}>
              {children(rows[0])}
            </Row>)}
        {drafts.map(loop => <Loop key={loop.id} instance={instance} tasks={[]} loop={loop}>{children}</Loop>)}
        {label && <div className="relative h-14">
          <Zone index={instance.selectedTasks.length} area="inset-0" />
          <Zone index={instance.selectedTasks.length} area="inset-0" level="block" />
        </div>}
      </div>
    </SortableContext>
    <DragOverlay dropAnimation={null}>
      {label && <div className="pointer-events-none flex w-max max-w-[240px] items-center gap-1 truncate rounded-lg border border-accent/40 bg-bg-elevated px-3 py-2 text-sm text-text-primary shadow-lg">
        <GripVertical size={14} />{label}
      </div>}
    </DragOverlay>
  </DndContext>;
}
