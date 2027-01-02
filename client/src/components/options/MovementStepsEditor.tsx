import { MovementStepFiles } from './MovementStepFiles';
import { MovementStepFields } from './MovementStepFields';
import { SelectDropdown } from '@/components/ui/SelectDropdown';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  DndContext, KeyboardSensor, MouseSensor, TouchSensor, closestCenter,
  useSensor, useSensors, type DragEndEvent,
} from '@dnd-kit/core';
import {
  SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { moveItem } from '@/utils/lists';
import { ArrowDown, ArrowUp, Copy, GripVertical, Plus, Trash2 } from 'lucide-react';
import {
  changeAction, directions, isTurn, isWalking, MAX_MOVEMENT_CELLS, movementCells, movementSummaryKey,
  parseSteps, summarizeSteps, validStep, type Direction, type MovementStep,
} from '@/tasks';

interface Props {
  label: ReactNode;
  value: string;
  disabled: boolean;
  error: string;
  onChange: (value: string) => void;
}

function SortableMovementStep({
  id, step, index, total, disabled, error, onChange, onMove, onDuplicate, onRemove,
}: {
  id: string;
  step: MovementStep;
  index: number;
  total: number;
  disabled: boolean;
  error: string;
  onChange: (step: MovementStep) => void;
  onMove: (delta: number) => void;
  onDuplicate: () => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id, disabled });
  const [direction] = step;
  const invalid = !validStep(step);
  return (
    <div ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform && { ...transform, x: 0, scaleX: 1, scaleY: 1 }), transition }}
      className="relative grid min-w-0 grid-cols-[auto_minmax(0,1fr)] @min-[390px]:grid-cols-[auto_minmax(0,1fr)_11rem] @min-[530px]:grid-cols-[auto_minmax(0,1fr)_11rem_auto] data-[dragging=true]:z-10 data-[dragging=true]:shadow-lg data-[dragging=true]:border-accent items-center gap-2 rounded-lg border border-border bg-bg-secondary p-2"
      data-testid="movement-step" data-dragging={isDragging}>
      <button type="button" {...attributes} {...listeners} disabled={disabled}
        className="flex min-h-9 min-w-9 touch-none cursor-grab items-center justify-center gap-1 rounded-md text-text-secondary hover:bg-bg-hover active:cursor-grabbing"
        data-mp-tooltip={t('movementSteps.drag')} aria-label={`${t('movementSteps.drag')} ${index + 1}`}>
        <GripVertical size={17} /><span className="text-xs tabular-nums">{index + 1}</span>
      </button>
      <SelectDropdown className="min-w-0" value={direction} ariaLabel={`${t('movementSteps.direction')} ${index + 1}`}
        disabled={disabled} onChange={next => onChange(changeAction(step, next as Direction))}
        options={directions.map(item => ({ value: item, label: t(`movementSteps.${item}`) }))} />
      <div className="col-span-full flex min-w-0 items-center gap-2 @min-[390px]:col-span-1">
        <MovementStepFields step={step} index={index} disabled={disabled} invalid={invalid} onChange={onChange} />
      </div>
      <div className="col-span-full flex items-center justify-end @min-[530px]:col-span-1">
        <button type="button" data-mp-tooltip={t('movementSteps.up')} aria-label={`${t('movementSteps.up')} ${index + 1}`}
          disabled={disabled || index === 0} onClick={() => onMove(-1)}
          className="rounded-md p-1.5 text-text-secondary hover:bg-bg-hover disabled:opacity-30"><ArrowUp size={16} /></button>
        <button type="button" data-mp-tooltip={t('movementSteps.down')} aria-label={`${t('movementSteps.down')} ${index + 1}`}
          disabled={disabled || index === total - 1} onClick={() => onMove(1)}
          className="rounded-md p-1.5 text-text-secondary hover:bg-bg-hover disabled:opacity-30"><ArrowDown size={16} /></button>
        <button type="button" data-mp-tooltip={t('movementSteps.copy')} aria-label={`${t('movementSteps.copy')} ${index + 1}`}
          disabled={disabled} onClick={onDuplicate}
          className="rounded-md p-1.5 text-text-secondary hover:bg-bg-hover disabled:opacity-30"><Copy size={15} /></button>
        <button type="button" data-mp-tooltip={t('movementSteps.remove')} aria-label={`${t('movementSteps.remove')} ${index + 1}`}
          disabled={disabled} onClick={onRemove}
          className="rounded-md p-1.5 text-text-secondary hover:bg-bg-hover hover:text-error disabled:opacity-30"><Trash2 size={15} /></button>
      </div>
      {invalid && !movementCells(step) && <p className="col-span-full text-xs text-error">{isTurn(direction) ? t('movementSteps.angle') : error}</p>}
    </div>
  );
}

const actionHints: Partial<Record<Direction, string>> = {
  enter_building: 'doorHint', exit_building: 'doorHint', neighbor_room: 'roomHint', neighbor_anchor: 'anchorHint',
  turn_left: 'angle', turn_right: 'angle', align_line: 'alignHint', align_grid: 'gridHint', align_player: 'playerHint',
  switch_tool: 'toolHint', fish_forward: 'fishHint',
};

export function MovementStepsEditor({ label, value, disabled, error, onChange }: Props) {
  const { t } = useTranslation();
  const steps = parseSteps(value);
  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 8 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  if (!steps) {
    return <div className="space-y-2 text-sm">
      <p className="text-error">{error}</p>
      <button type="button" disabled={disabled} onClick={() => onChange('[]')}>{t('movementSteps.clear')}</button>
    </div>;
  }
  const save = (next: MovementStep[]) => onChange(JSON.stringify(next));
  const move = (index: number, delta: number) => {
    save(moveItem(steps, index, index + delta));
  };
  const handleDragEnd = ({ active, over }: DragEndEvent) => {
    if (!over || active.id === over.id) return;
    save(moveItem(steps, ids.indexOf(String(active.id)), ids.indexOf(String(over.id))));
  };
  const ids = steps.map((_, index) => `step-${index}`);
  const summary = summarizeSteps(steps);
  return (
    <div className="@container min-w-0 space-y-3">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">{label}</div>
        {steps.length > 0 && summary && <span className="shrink-0 text-xs tabular-nums text-text-secondary">
          {t(movementSummaryKey(summary), { ...summary })}
        </span>}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <MovementStepFiles steps={steps} disabled={disabled} invalid={!summary} save={save} />
      </div>
      {steps.length === 0 && <p className="rounded-lg border border-dashed border-border p-4 text-center text-sm text-text-secondary">
        {t('movementSteps.empty')}
      </p>}
      {steps.some(([d]) => isWalking(d)) && <p className="text-xs text-text-secondary">
        {t('movementSteps.cellHint', { max: MAX_MOVEMENT_CELLS })}
      </p>}
      {Array.from(new Set(steps.map(([direction]) => actionHints[direction]))).map(hint =>
        hint && <p key={hint} className="text-xs text-text-secondary">{t(`movementSteps.${hint}`)}</p>
      )}
      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
        <SortableContext items={ids} strategy={verticalListSortingStrategy}>
          <div className="space-y-2">
            {steps.map((step, index) => (
              <SortableMovementStep key={ids[index]} id={ids[index]} step={step} index={index} total={steps.length}
                disabled={disabled} error={error} onChange={updated => {
                  const next = steps.slice(); next[index] = updated; save(next);
                }} onMove={delta => move(index, delta)} onDuplicate={() => save([
                  ...steps.slice(0, index + 1), [...step] as MovementStep, ...steps.slice(index + 1),
                ])} onRemove={() => save(steps.filter((_, item) => item !== index))} />
            ))}
          </div>
        </SortableContext>
      </DndContext>
      <button type="button" disabled={disabled} onClick={() => save([...steps, ['forward', '1']])}
        className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-dashed border-border px-3 text-sm text-text-secondary hover:border-accent hover:text-accent disabled:opacity-40">
        <Plus size={16} />{t('movementSteps.add')}
      </button>
      <p className="text-xs text-text-secondary">{t('movementSteps.hint')}</p>
    </div>
  );
}
