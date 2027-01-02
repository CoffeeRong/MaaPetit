import { describe, expect, it } from 'vitest';
import { FlowHistory, type FlowEdit } from '@/features/tasks/useFlowHistory';
import {
  buildTabConfigExportText, importTabConfigFromText, materializeImportedTabTasks,
} from '@/features/tasks/tabExportImport';
import { toolNames, changeAction, parseStepFile, movementStepsSummary } from '@/tasks/movementSteps';
import type { Instance, ProjectInterface, SelectedTask } from '@/types/interface';
import movement from '../../tests/fixtures/movement_tools.json';

const raw = JSON.stringify(movement.route);
const task = (id: string): SelectedTask => ({
  id, enabled: true, expanded: true, taskName: 'custom_movement',
  loop: { id: 'group', rounds: 3 },
  optionValues: { CustomMovement_Movements: { type: 'input', values: { steps: raw } } },
});
const project: ProjectInterface = {
  name: 'MaaPetit', interface_version: 2,
  task: [{ name: 'custom_movement', entry: 'Move', option: ['CustomMovement_Movements'] }],
  controller: [], resource: [],
  option: { CustomMovement_Movements: {
    type: 'input', inputs: [{ name: 'steps', default: '[]', input_type: 'movement_steps' }],
  } },
};

describe('custom steps and flow editing', () => {
  it('checks the shared contract and rejects partial file imports', () => {
    expect(toolNames).toEqual(movement.tools);
    expect(changeAction(['wait', '1'], 'switch_tool')).toEqual(['switch_tool', 'rod']);
    expect(changeAction(['switch_tool', 'axe'], 'fish_forward')).toEqual(['fish_forward', '0']);
    expect(parseStepFile('\uFEFF' + raw)).toEqual(movement.route);
    expect(movementStepsSummary(raw)).toMatchObject({ count: 4, fishing: true });
    expect(Number.isFinite(movementStepsSummary(raw)?.time)).toBe(true);
    for (const step of movement.invalid) {
      expect(parseStepFile(JSON.stringify([...movement.route, step]))).toBeNull();
    }
    for (const bad of ['[', '[]', '{}', 'false', '[["wait",2]]']) expect(parseStepFile(bad)).toBeNull();
  });

  it('summarizes mixed actions without treating a target or a precision level as time', () => {
    const route = [['align_line', 'fine'], ['neighbor_room', 'any'], ['fish_forward', '0'], ['wait', '1.135']];
    expect(movementStepsSummary(JSON.stringify(route))).toEqual({
      count: 4, time: 1.135, alignment: true, transition: true, fishing: true,
    });
    expect(movementStepsSummary(JSON.stringify([...route, ['wait', '1.']]))).toBeNull();
  });

  it('restores removed steps, empty drafts and focus, ignoring panel toggles', () => {
    const history = new FlowHistory();
    const empty: FlowEdit = { selectedId: null, selectedTasks: [], drafts: [] };
    const draft = { ...empty, drafts: [{ id: 'group', rounds: 3 }] };
    history.record(empty);
    history.record(draft);
    history.record({ ...empty, selectedId: '1', selectedTasks: [task('1')] });
    history.record({ ...empty, selectedId: '1', selectedTasks: [{ ...task('1'), expanded: false }] });
    history.record(empty);
    expect(history.move(false)?.selectedId).toBe('1');
    expect(history.move(false)).toEqual(draft);
    expect(history.move(true)?.selectedTasks[0].expanded).toBe(false);
    history.record({ ...empty, selectedTasks: [task('2')] });
    expect(history.canRedo).toBe(false);
  });

  it('keeps groups, step data and rounds, assigning fresh IDs on import', async () => {
    const flow: Instance = { id: 'flow', name: '循环', selectedTasks: [task('a'), task('b')], isRunning: false };
    const text = await buildTabConfigExportText(flow, project.name, '', '', project.option);
    const { payload } = await importTabConfigFromText(project.name, text);
    const { tasks } = materializeImportedTabTasks(payload.selectedTasks, project, project.name);
    expect(tasks).toHaveLength(2);
    expect(tasks[0].id).not.toEqual('a');
    expect(tasks[0].loop?.id).not.toEqual('group');
    expect(tasks[0].loop?.rounds).toBe(3);
    expect(tasks[0].loop).toEqual(tasks[1].loop);
    expect(tasks[0].optionValues).toEqual(task('a').optionValues);
    for (const invalid of [
      [task('a'), { ...task('b'), loop: undefined }, task('c')],
      [task('a'), { ...task('b'), loop: { id: 'group', rounds: 4 } }],
      [{ ...task('a'), loop: { id: '', rounds: 2 } }],
      [{ ...task('a'), loop: { id: 'group', rounds: 1 } }],
      [{ ...task('a'), loop: { id: 'group', rounds: 202 } }],
      ['a', 'b'].map(id => ({ ...task(id), loop: { id: 'group', rounds: 102 } })),
    ]) {
      const bad = await buildTabConfigExportText({ ...flow, selectedTasks: invalid }, project.name);
      await expect(importTabConfigFromText(project.name, bad)).rejects.toThrow('invalid_format');
    }
  });
});
