import { readFileSync } from 'node:fs';
import type { TFunction } from 'i18next';
import { describe, expect, it } from 'vitest';
import type { InputItem, InputOption, OptionDefinition, OptionValue, ProjectInterface, SelectedTask } from '@/types/interface';
import {
  AUTO_COOK_MAX_PORTIONS,
  AUTO_COOK_MAX_RESERVE,
  autoCookParams,
  planFromOption,
  planOptionValue,
  reserveFromOption,
  reserveOptionValue,
  sanitizePlan,
  slotCandidates,
} from '@/utils/cookingAutoCookPlan';
import {
  COOKING_OPTION_MAX_COUNT,
  cookingOptionParams,
  cookingOptionSummary,
  nestedCookingSummaries,
} from '@/utils/cookingPlanOption';
import { CUISINE_RECIPES } from '@/utils/cuisineRecipes';
import { getInputFieldPatternError, validateInstanceInputOptions } from '@/utils/inputOptionValidation';

const cooking = JSON.parse(readFileSync(new URL('../../tasks/Cooking.json', import.meta.url), 'utf8')) as {
  task: ProjectInterface['task'];
  option: Record<string, OptionDefinition>;
};
const options = cooking.option;
const projectInterface: ProjectInterface = {
  interface_version: 2,
  name: 'MaaPetit',
  controller: [{ name: 'petit_windows', type: 'Win32' }],
  resource: [{ name: 'default', path: ['./resource'] }],
  task: cooking.task.filter((task) => task.name === 'auto_cook_next'),
  option: options,
};
const field = (key: string) => (options[key] as InputOption).inputs[0];
const planInput = field('AutoCookNext_Plan');
const reserveInput = field('AutoCookNext_Reserve');
const t = ((key: string, params?: Record<string, unknown>) =>
  params ? `${key}(${Object.entries(params).map(([name, value]) => `${name}=${String(value)}`).join(',')})` : key) as TFunction;

const soup = CUISINE_RECIPES.find((recipe) => recipe.name === '时鱼汤')!;
const fish = slotCandidates(soup)[0][0];
const plan = sanitizePlan({
  entries: [
    { recipe: '时鱼汤', portions: 8, materials: [fish, null] },
    { recipe: '菌菇汤', portions: 0 },
    { recipe: '天然沙拉', portions: 3 },
  ],
  reserve: { [fish]: { stars: [1], keep: { 1: 10, 2: 0 } }, 41006: { keep: {} }, 41002: 4 },
});

function task(values: Record<string, OptionValue>): SelectedTask {
  return { id: 't1', taskName: 'auto_cook_next', enabled: true, optionValues: values, expanded: false } as SelectedTask;
}
const input = (key: string, value: string): Record<string, OptionValue> => ({
  [key]: { type: 'input', values: { [key === 'AutoCookNext_Plan' ? 'plan' : 'reserve']: value } },
});

describe('the task options store what the workbench tab sends', () => {
  it('writes the plan and the reserve in the shape of autoCookParams', () => {
    const sent = autoCookParams(plan);
    expect(JSON.parse(planOptionValue(plan.entries))).toEqual(sent.plan);
    // The auto-cook task only cooks: exploring is the auto-explore tab, so no entry carries a target.
    expect(JSON.parse(planOptionValue(plan.entries))[1]).not.toHaveProperty('target');
    // A row of zeros stays in the editor (so clearing the counts does not drop it); the agent ignores it.
    expect(sent.reserve).toEqual({ [fish]: { stars: [1], keep: { 1: 10 } }, 41002: 4 });
    expect(JSON.parse(reserveOptionValue(plan.reserve))).toEqual({
      [fish]: { stars: [1], keep: { 1: 10, 2: 0 } }, 41006: { keep: {} }, 41002: 4,
    });
    expect(planFromOption(planOptionValue(plan.entries))).toEqual(plan.entries);
    expect(reserveFromOption(reserveOptionValue(plan.reserve))).toEqual(plan.reserve);
    expect([AUTO_COOK_MAX_PORTIONS, AUTO_COOK_MAX_RESERVE]).toEqual([COOKING_OPTION_MAX_COUNT, COOKING_OPTION_MAX_COUNT]);
  });

  it('defaults to an empty list and reads empty text the same way', () => {
    expect([planInput.input_type, planInput.default, reserveInput.input_type, reserveInput.default])
      .toEqual(['cooking_plan', '[]', 'cooking_reserve', '{}']);
    expect([planFromOption(''), planFromOption('[]'), reserveFromOption(''), reserveFromOption('{}')]).toEqual([[], [], {}, {}]);
    // Unknown dishes and ingredients are dropped as on the tab; the agent ignores and logs them too.
    expect(planFromOption('[{"recipe":"不存在的菜","portions":1}]')).toEqual([]);
    expect(reserveFromOption('{"999999":3}')).toEqual({});
  });
});

describe('option validation', () => {
  const bad = (item: InputItem, value: string) => getInputFieldPatternError(item, value);

  it('flags text that is not JSON or has the wrong shape', () => {
    for (const value of [
      '时鱼汤*8',
      '{}',
      '[{"recipe": 1, "portions": 1}]',
      '[{"recipe": "时鱼汤"}]',
      '[{"recipe": "时鱼汤", "portions": "5"}]',
      '[{"recipe": "时鱼汤", "portions": 1000}]',
      '[{"recipe": "时鱼汤", "portions": 1.5}]',
      '[{"recipe": "时鱼汤", "portions": 1, "materials": "鲑鱼"}]',
      '[{"recipe": "时鱼汤", "portions": 1, "materials": [["41002", 7]]}]',
      '[{"recipe": "时鱼汤", "portions": 1, "target": "later"}]',
    ]) {
      expect(bad(planInput, value), value).toBe(true);
    }
    for (const value of ['', '[]', planOptionValue(plan.entries)]) expect(bad(planInput, value), value).toBe(false);
    for (const value of [
      '鲑鱼*10', '[]', '{"41002": -1}', '{"41002": 1.5}', '{"41002": "3"}', '{"41002": 1000}',
      '{"41002": {"stars": []}}', '{"41002": {"stars": [4]}}', '{"41002": {"stars": ["1"]}}', '{"41002": {"stars": 1}}',
      '{"41002": {"keep": {"4": 1}}}', '{"41002": {"keep": {"1": -1}}}', '{"41002": {"keep": {"1": 2.5}}}',
      '{"41002": {"keep": [1]}}', '{"41002": [1]}', '{"41002": null}',
    ]) {
      expect(bad(reserveInput, value), value).toBe(true);
    }
    for (const value of [
      '', '{}', reserveOptionValue(plan.reserve), '{"41002": 3}', '{"41002": {}}', '{"30161": {"keep": {"0": 5}}}',
      '{"41002": {"stars": [1, 3], "keep": {"1": 4, "2": 0, "3": 6}}}',
    ]) {
      expect(bad(reserveInput, value), value).toBe(false);
    }
  });

  it('blocks a start with a broken list only while the recipe list is chosen', () => {
    const broken = { ...input('AutoCookNext_Plan', '时鱼汤*8'), ...input('AutoCookNext_Reserve', '[') };
    const chosen = { AutoCookNext_Scope: { type: 'select', caseName: 'plan' } } as Record<string, OptionValue>;
    const violations = validateInstanceInputOptions([task({ ...broken, ...chosen })], projectInterface, 'petit_windows', 'default');
    expect(violations.map((violation) => [violation.optionKey, violation.patternMsg])).toEqual([
      ['AutoCookNext_Plan', '$option.AutoCookNext_Plan.error'],
      ['AutoCookNext_Reserve', '$option.AutoCookNext_Reserve.error'],
    ]);
    expect(validateInstanceInputOptions([task(broken)], projectInterface, 'petit_windows', 'default')).toEqual([]);
  });
});

describe('task list summary', () => {
  it('names the dishes and the reserve, and leaves an empty reserve out', () => {
    expect(cookingOptionSummary(planInput, planOptionValue(plan.entries), t)).toBe('cookingPlanOption.summaryDishes(count=3)');
    expect(cookingOptionSummary(planInput, '[]', t)).toBe('cookingPlanOption.summaryEmpty');
    // An old explore-only entry (0 portions) runs no more, as the editor shows: it is not counted.
    const old = JSON.stringify([{ recipe: '时鱼汤', portions: 0, target: 'unlock' }, { recipe: '菌菇汤', portions: 2, target: 'unlock' }]);
    expect(cookingOptionSummary(planInput, old, t)).toBe('cookingPlanOption.summaryDishes(count=1)');
    expect(cookingOptionSummary(planInput, 'oops', t)).toBe('taskRuntime.inputFormatError');
    expect(cookingOptionSummary(reserveInput, '[1]', t)).toBe('taskRuntime.inputFormatError');
    expect(cookingOptionSummary(reserveInput, '{"41002": 3, "41006": 0}', t)).toBe('cookingPlanOption.summaryReserve(count=1)');
    expect(cookingOptionSummary(reserveInput, '{"41006": 0}', t)).toBeNull();
    expect(cookingOptionSummary(reserveInput, JSON.stringify({
      41002: { keep: { 1: 4 } }, 41003: { stars: [1], keep: {} }, 41006: { keep: { 2: 0 } }, 41001: 2,
    }), t)).toBe('cookingPlanOption.summaryReserve(count=3)');
    expect(cookingOptionSummary(reserveInput, '{"41006": {"keep": {"1": 0}}}', t)).toBeNull();
    expect(cookingOptionSummary({ input_type: 'movement_steps' }, '[]', t)).toBeNull();
  });

  it('says a value cannot be read with a text every language has', async () => {
    const lookup = (bundle: unknown, key: string) =>
      key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], bundle);
    const keys: string[] = [];
    const record = ((key: string) => (keys.push(key), key)) as unknown as TFunction;
    cookingOptionSummary(planInput, 'oops', record);
    cookingOptionSummary(reserveInput, '{', record);
    expect(keys).toHaveLength(2);
    for (const locale of ['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR', 'vi-VN']) {
      const bundle = (await import(`../src/i18n/locales/${locale}.ts`)).default;
      for (const key of keys) expect(typeof lookup(bundle, key), `${locale} ${key}`).toBe('string');
    }
  });

  it('follows the chosen case of the scope option', () => {
    const nested = (options.AutoCookNext_Scope as { cases: { name: string; option?: string[] }[] }).cases
      .find((item) => item.name === 'plan')!.option!;
    const values = { ...input('AutoCookNext_Plan', planOptionValue(plan.entries)), ...input('AutoCookNext_Reserve', '{"41002": 4}') };
    expect(nestedCookingSummaries(nested, values, options, t)).toEqual([
      'cookingPlanOption.summaryDishes(count=3)',
      'cookingPlanOption.summaryReserve(count=1)',
    ]);
    // Not saved yet: the defaults, an empty list and no reserve.
    expect(nestedCookingSummaries(nested, {}, options, t)).toEqual(['cookingPlanOption.summaryEmpty']);
    expect(nestedCookingSummaries([], values, options, t)).toEqual([]);
  });
});

describe('the editor context', () => {
  it('reads the list, ranges and reserve the agent will get from the same task', () => {
    const values: Record<string, OptionValue> = {
      AutoCookNext_Scope: { type: 'select', caseName: 'plan' },
      AutoCookNext_MaxQuality: { type: 'select', caseName: 'purple' },
      AutoCookNext_MaxStars: { type: 'select', caseName: '2' },
      ...input('AutoCookNext_Plan', planOptionValue(plan.entries)),
      ...input('AutoCookNext_Reserve', reserveOptionValue(plan.reserve)),
    };
    const params = cookingOptionParams(task(values), projectInterface, 'MaaPetit_AutoCookNext', 'petit_windows', 'default');
    expect(params).toMatchObject({ max_quality: 'purple', max_stars: 2 });
    expect(planFromOption(params.plan as string)).toEqual(plan.entries);
    expect(reserveFromOption(params.reserve as string)).toEqual(plan.reserve);
    expect(cookingOptionParams(undefined, projectInterface, 'MaaPetit_AutoCookNext')).toEqual({});
  });
});
