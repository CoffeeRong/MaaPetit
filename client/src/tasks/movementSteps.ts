import type { OptionValue } from '@/types/interface';

export const directions = ['forward', 'backward', 'left', 'right', 'wait', 'turn_left', 'turn_right', 'align_line', 'align_grid', 'align_player', 'pickup_tap', 'pickup_hold', 'left_tap', 'left_hold',
  'chair_sit', 'chair_stand', 'chair_left', 'chair_right', 'enter_building', 'exit_building', 'neighbor_room', 'neighbor_anchor', 'switch_tool', 'fish_forward', 'off'] as const;
export const toolNames = ['hand', 'rod', 'net', 'tongs', 'axe', 'shovel', 'water', 'roller'] as const;
export type Direction = typeof directions[number];
export type MovementStep = [Direction, string];

export const isRoomAction = (d: Direction) => d === 'neighbor_room' || d === 'neighbor_anchor';
export const isDoor = (d: Direction) => d === 'enter_building' || d === 'exit_building';
export const alignmentLevels = [
  { value: 'fast', label: 'precisionFast', align_line: '0.10', align_grid: '4', align_player: '4' },
  { value: '0', label: 'precisionStandard', align_line: '0.05', align_grid: '2.5', align_player: '2' },
  { value: 'fine', label: 'precisionFine', align_line: '0.03', align_grid: '1', align_player: '1' },
] as const;
export const isAlignment = (d: Direction): d is 'align_line' | 'align_grid' | 'align_player' =>
  d === 'align_line' || d === 'align_grid' || d === 'align_player';
export const isTurn = (d: Direction) => d === 'turn_left' || d === 'turn_right';

export const CHAIR_SECONDS = '2';
export const isChair = (d: Direction) => d.startsWith('chair_');

const presets: Partial<Record<Direction, string>> = {
  switch_tool: 'rod', fish_forward: '0',
  enter_building: '0', exit_building: '0', neighbor_room: 'any', neighbor_anchor: 'any',
  align_line: '0', align_grid: '0', align_player: '0', pickup_tap: '0.08', pickup_hold: '0.65', left_tap: '0.08', left_hold: '2.5',
};

export function changeAction([prev, value]: MovementStep, next: Direction): MovementStep {
  if (next === 'wait' && movementCells([prev, value])) return [next, movementSeconds([prev, value])];
  if (next === prev || (isRoomAction(prev) && isRoomAction(next))) return [next, value];
  if (isChair(next)) return [next, CHAIR_SECONDS];
  if (isTurn(next)) return [next, isTurn(prev) ? value : '90'];
  return [next, presets[next] ?? (isTurn(prev) || isChair(prev) || presets[prev] ? '1' : value)];
}

// Preview the upstream CN straight hold from rest. Both sides test the same fixtures.
// Store grid input explicitly so a manually entered duration never becomes read-only.
const CELL_METERS = 0.6;
const WALK_MPS = 2.9924;
const START_SECONDS = 0.070;
export const MAX_MOVEMENT_CELLS = Math.floor((30 - START_SECONDS) * WALK_MPS / CELL_METERS);

export function cellsToSeconds(cells: string): string {
  if (!/^[1-9]\d{0,2}$/.test(cells) || Number(cells) > MAX_MOVEMENT_CELLS) return '';
  return (Number(cells) * CELL_METERS / WALK_MPS + START_SECONDS).toFixed(3);
}

export const isWalking = (d: Direction) => ['forward', 'backward', 'left', 'right'].includes(d);

export function movementCells([direction, value]: MovementStep): string {
  return isWalking(direction) && /^cells:\d+$/.test(value)
    ? value.slice(6) : '';
}

export function movementSeconds(step: MovementStep): string {
  const cells = movementCells(step);
  return cells ? cellsToSeconds(cells) : step[1];
}

// Keep duration text while editing, including incomplete decimals.
export function parseSteps(value: string): MovementStep[] | null {
  try {
    const steps = JSON.parse(value);
    if (!Array.isArray(steps) || !steps.every(step =>
      Array.isArray(step) && step.length === 2 && directions.includes(step[0]) &&
      typeof step[1] === 'string',
    )) return null;
    return steps;
  } catch {
    return null;
  }
}

export function validStep([direction, seconds]: MovementStep): boolean {
  if (direction === 'off') return true;
  if (isRoomAction(direction)) return seconds === 'any' || /^[一-鿿]{1,12}$/.test(seconds);
  if (isAlignment(direction)) return alignmentLevels.some(level => level.value === seconds);
  if (direction === 'switch_tool') return toolNames.some(name => name === seconds);
  if (direction === 'fish_forward' || isDoor(direction)) return seconds === '0' || seconds === '0.0';
  if (isChair(direction)) return /^2(?:[.]0{1,3})?$/.test(seconds.trim());
  if (isTurn(direction)) return /^[1-9][0-9]{0,2}(?:[.][0-9]{1,3})?$/.test(seconds.trim()) &&
    Number(seconds) <= 360;
  if (movementCells([direction, seconds])) return movementSeconds([direction, seconds]) !== '';
  return /^(?:0|[1-9][0-9]?)(?:[.][0-9]{1,3})?$/.test(seconds.trim()) &&
    Number(seconds) >= 0.01 && Number(seconds) <= 30;
}

export function parseStepFile(text: string): MovementStep[] | null {
  const steps = parseSteps(text.replace(/^\uFEFF/, ''));
  return steps?.length && steps.every(validStep) ? steps : null;
}

function stepSeconds(step: MovementStep) {
  const [direction, value] = step;
  if (direction === 'switch_tool') return 0.32 + 0.12 + 0.5; // Tab, hover, click
  if (direction === 'off' || isRoomAction(direction) || isAlignment(direction)) return 0;
  if (isTurn(direction)) return Math.ceil(Number(value) / 15) * 0.06 + 0.14;
  return Number(movementSeconds(step));
}

interface MovementSummary {
  count: number;
  time: number;
  alignment?: boolean;
  transition?: boolean;
  fishing?: boolean;
}

export function movementSummaryKey(summary: MovementSummary) {
  if (summary.fishing) return 'movementSteps.fishSummary';
  if (summary.transition) return 'movementSteps.travelSummary';
  if (summary.alignment) return 'movementSteps.alignSummary';
  return 'movementSteps.summary';
}

export function movementStepsSummary(value: string): MovementSummary | null {
  const steps = parseSteps(value);
  return steps && summarizeSteps(steps);
}

export function summarizeSteps(steps: readonly MovementStep[]): MovementSummary | null {
  const summary: MovementSummary = { count: steps.length, time: 0 };
  for (const step of steps) {
    if (!validStep(step)) return null;
    const [direction] = step;
    if (direction === 'fish_forward') summary.fishing = true;
    if (isDoor(direction) || isRoomAction(direction)) summary.transition = true;
    if (isAlignment(direction)) summary.alignment = true;
    summary.time += stepSeconds(step);
  }
  summary.time = Number(summary.time.toFixed(3));
  return summary;
}

// Upgrade saved per-step options before the store drops obsolete keys.
export function migrateRecoverySteps(values: Record<string, OptionValue>, defaults: string) {
  if (values.AutoRecovery_Movements || !Object.keys(values).some(key =>
    /^AutoRecovery_Step[1-4](Seconds)?$/.test(key),
  )) return values;
  const steps = parseSteps(defaults);
  if (!steps) return values;
  const updated = { ...values };
  steps.forEach((step, i) => {
    const key = 'AutoRecovery_Step' + (i + 1);
    const direction = updated[key];
    const duration = updated[key + 'Seconds'];
    if (direction?.type === 'select' && directions.some(d => d === direction.caseName)) {
      step[0] = direction.caseName as Direction;
    }
    if (duration?.type === 'input') step[1] = duration.values.seconds ?? step[1];
    delete updated[key];
    delete updated[key + 'Seconds'];
  });
  updated.AutoRecovery_Movements = { type: 'input', values: { steps: JSON.stringify(steps) } };
  return updated;
}
