import precision from '../../tests/fixtures/movement_precision.json';
import travel from '../../tests/fixtures/movement_travel.json';
import timings from '../../tests/fixtures/movement_cells.json';
import { expect, it } from 'vitest';
import {
  alignmentLevels, changeAction, cellsToSeconds, movementCells, movementSeconds, validStep, movementStepsSummary, MAX_MOVEMENT_CELLS,
} from '@/tasks/movementSteps';

it('treats visual alignment as a parameter-free step with variable duration', () => {
  const align = changeAction(['turn_right', '90'], 'align_line');
  expect(align).toEqual(['align_line', '0']);
  expect(validStep(['align_line', '1'])).toBe(false);
  expect(movementStepsSummary(JSON.stringify([align, ['forward', '1']]))).toEqual({count: 2, time: 1, alignment: true});
  expect(changeAction(align, 'forward')).toEqual(['forward', '1']);
});

it('uses a fixed animation delay for chair taps independently of camera yaw', () => {
  const steps = (['chair_sit', 'chair_left', 'chair_right', 'chair_stand'] as const)
    .map(action => changeAction(['turn_left', '90'], action));
  expect(steps.every(validStep)).toBe(true);
  expect(movementStepsSummary(JSON.stringify(steps))).toEqual({ count: 4, time: 8 });
  expect(validStep(['chair_left', '90'])).toBe(false);
  expect(changeAction(steps[1], 'turn_left')).toEqual(['turn_left', '90']);
  expect(changeAction(steps[1], 'left')).toEqual(['left', '1']);
});

it('keeps degrees separate from seconds and presets tool holds', () => {
  expect(changeAction(['forward', '2'], 'turn_left')).toEqual(['turn_left', '90']);
  expect(changeAction(['turn_left', '45'], 'turn_right')).toEqual(['turn_right', '45']);
  expect(changeAction(['turn_right', '180'], 'left_hold')).toEqual(['left_hold', '2.5']);
  expect(changeAction(['left_hold', '2.5'], 'pickup_tap')).toEqual(['pickup_tap', '0.08']);
  expect(validStep(['turn_left', '360'])).toBe(true);
  expect(validStep(['turn_right', '360.01'])).toBe(false);
  expect(movementStepsSummary('[["turn_left","90"],["pickup_hold","0.65"]]')).toEqual({ count: 2, time: 1.15 });
});

it('previews the same straight holds as the navigation model', () => {
  expect(MAX_MOVEMENT_CELLS).toBe(149);
  for (const [n, seconds] of Object.entries(timings)) {
    expect(cellsToSeconds(n)).toBe(seconds);
    expect(movementSeconds(['forward', 'cells:' + n])).toBe(seconds);
  }
  for (let n = 1; n <= MAX_MOVEMENT_CELLS; n++) {
    expect(validStep(['forward', 'cells:' + n])).toBe(true);
  }
  for (const count of ['0', '150', '', '1.5', '-4', 'bad']) {
    expect(validStep(['right', 'cells:' + count])).toBe(false);
  }
  expect(validStep(['wait', 'cells:3'])).toBe(false);
  expect(changeAction(['left', 'cells:3'], 'wait')).toEqual(['wait', '0.672']);
});

it('preserves manual seconds, including durations equal to grid estimates', () => {
  for (const value of ['0.24', '0.72', '0.672', '0.011']) {
    expect(movementCells(['forward', value])).toBe('');
    expect(validStep(['forward', value])).toBe(true);
  }
  expect(validStep(['wait', '0.1234'])).toBe(false);
  expect(validStep(['turn_left', '90.123'])).toBe(true);
  expect(movementStepsSummary('[["left","cells:3"],["wait","0.123"]]')).toEqual({count: 2, time: 0.795});
});

it('keeps paving and stripe alignment distinct and parameter-free', () => {
  const grid = changeAction(['forward', 'cells:3'], 'align_grid');
  expect(grid).toEqual(['align_grid', '0']);
  expect(validStep(['align_grid', '1'])).toBe(false);
  expect(changeAction(grid, 'align_line')).toEqual(['align_line', '0']);
  expect(changeAction(grid, 'forward')).toEqual(['forward', '1']);
  expect(movementStepsSummary(JSON.stringify([grid]))).toEqual({count: 1, time: 0, alignment: true});
});

it('separates door and room targets from durations and alignment', () => {
  const enter = changeAction(['forward', 'cells:1'], 'enter_building');
  const exit = changeAction(enter, 'exit_building');
  const room = changeAction(exit, 'neighbor_room');
  expect(enter).toEqual(['enter_building','0']);
  expect(exit).toEqual(['exit_building','0']);
  expect(room).toEqual(['neighbor_room','any']);
  for (const [action, value, valid] of travel) {
    expect(validStep([action, value] as Parameters<typeof validStep>[0])).toBe(valid);
  }
  expect(changeAction(['neighbor_room','云果'], 'forward')).toEqual(['forward','1']);
  const data = [enter,exit,room,['neighbor_room','云果'],['wait','0.123']];
  expect(movementStepsSummary(JSON.stringify(data))).toEqual({count:5,time:0.123,transition:true});
});

it('aligns the view to the character without a duration', () => {
  const step = changeAction(['forward', 'cells:3'], 'align_player');
  expect(step).toEqual(['align_player', '0']);
  expect(validStep(['align_player', '1'])).toBe(false);
  expect(changeAction(step, 'right')).toEqual(['right', '1']);
  expect(movementStepsSummary(JSON.stringify([step]))).toEqual({ count: 1, time: 0, alignment: true });
});

it('keeps alignment levels separate from durations', () => {
  for (const level of alignmentLevels) {
    expect([+level.align_line, +level.align_grid, +level.align_player]).toEqual(precision[level.value]);
    for (const d of ['align_line', 'align_grid', 'align_player'] as const) {
      expect(validStep([d, level.value])).toBe(true);
      expect(changeAction([d, level.value], 'forward')).toEqual(['forward', '1']);
      expect(movementStepsSummary(JSON.stringify([[d, level.value]]))?.time).toBe(0);
    }
  }
});

it('keeps the selected resident between visiting and positioning', () => {
  expect(changeAction(['forward', '1'], 'neighbor_anchor')).toEqual(['neighbor_anchor', 'any']);
  const anchor = changeAction(['neighbor_room', '绵朵莉'], 'neighbor_anchor');
  expect(anchor).toEqual(['neighbor_anchor', '绵朵莉']);
  expect(changeAction(anchor, 'neighbor_room')).toEqual(['neighbor_room', '绵朵莉']);
  expect(changeAction(anchor, 'forward')).toEqual(['forward', '1']);
  expect(movementStepsSummary(JSON.stringify([anchor]))).toEqual({ count: 1, time: 0, transition: true });
});
