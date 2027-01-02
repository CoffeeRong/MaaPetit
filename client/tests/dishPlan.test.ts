import { describe, expect, it } from 'vitest';
import { dishRows, editDishLevels, parseDishScan, planDishes, type DishStack } from '@/records/dishShop';

const stew: DishStack = {
  slot: 14, name: '果香鱼壶', stamina: 70, buff: true, perfect: false,
  prices: [...Array(9).fill(53), 31],
};

describe('shop disposal', () => {
  it('sells only the expensive servings from a mixed stack', () => {
    const plan = planDishes([stew], { mode: 'ratio', value: 2 }, new Set(), new Map());
    expect(plan.sell[14]).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
    expect(plan.coins).toBe(477);
    expect(plan.stamina).toBe(70);
  });
  it('keeps threshold ties and accounts for protected and manual reserves first', () => {
    const dishes = [stew, { ...stew, slot: 15, prices: [35, 35] }];
    expect(planDishes(dishes, { mode: 'ratio', value: 2 }, new Set(), new Map()).sell[15]).toBeUndefined();
    const plan = planDishes(dishes, { mode: 'reserve', value: 210 }, new Set([15]), new Map([['14/53', 8]]));
    expect(plan.sell[14]).toContain(9);
    expect(plan.stamina).toBe(210);
    expect(plan.sell[15]).toBeUndefined();
  });
  it('falls back to the automatic plan for invalid manual quantities', () => {
    for (const mode of ['reserve', 'ratio'] as const) {
      const policy = { mode, value: 2 };
      const auto = planDishes([stew], policy, new Set(), new Map());
      expect(planDishes([stew], policy, new Set(), new Map([['14/53', NaN]]))).toEqual(auto);
    }
  });
  it('rejects stale or malformed snapshots', () => {
    const scan = { scan: 'old', time: new Date().toISOString(), dishes: [stew], skipped: 0 };
    expect(parseDishScan(JSON.stringify({ ...scan, uid: 'private' }), 'old')).toEqual(scan);
    expect(() => parseDishScan(JSON.stringify(scan), 'new')).toThrow();
    expect(() => parseDishScan(JSON.stringify({ ...scan, dishes: [stew, stew] }), 'old')).toThrow();
  });
});

it('combines matching price levels and distributes edits across physical slots', () => {
  const dishes = [
    { ...stew, slot: 16, prices: [53, 31, 53] }, stew,
    { ...stew, slot: 17, buff: false }, { ...stew, slot: 18, perfect: true },
    { ...stew, slot: 19, stamina: 80 },
  ];
  const plan = (edits = new Map<string, number>()) =>
    planDishes(dishes, { mode: 'ratio', value: 2 }, new Set(), edits);
  const rows = dishRows(plan().groups);
  expect(rows).toHaveLength(4);
  const row = rows.find(r => r.owned === 13)!;
  expect(row).toMatchObject({ sell: 11, coins: 583 });
  const level = row.levels[1];
  const edits = editDishLevels(new Map(), [level], 10);
  expect(plan(edits).sell[16]).toEqual([0]);
  expect(plan(editDishLevels(edits, [level], 3)).sell[16]).toBeUndefined();
  expect(plan(editDishLevels(edits, row.levels))).toEqual(plan());
});
