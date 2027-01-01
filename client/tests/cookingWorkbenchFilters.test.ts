import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n, { setLanguage } from '@/i18n';
import type { CookingChanges, CookingRecord } from '@/records/cooking/cookingRecord';
import type { Inventory } from '@/records/inventory/inventory';
import { accountsOf, forget, toldRecord } from './stubs/accountRecord';
import { inventoryOf, partlyKnown } from './stubs/inventory';
import { makeWorkbenchDom, WorkbenchElement, WorkbenchEvent } from './stubs/workbenchDom';

const toast = vi.hoisted(() => ({ success: vi.fn(), dismiss: vi.fn() }));
vi.mock('sonner', () => ({ toast }));
const host = vi.hoisted(() => ({ records: new Map<string, unknown>(), change: vi.fn() }));
vi.mock('@/utils/hostClient', async () => (await import('./stubs/accountRecord')).withRecords({
  change: (name, key, changes) => host.change(name, key, changes),
  read: (record, account) => host.records.get(`${record} ${account ?? 'CN:100001'}`),
}));
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));

import { CookingWorkbenchModal } from '@/features/cooking/CookingWorkbenchModal';
import { CookingRecipeCollection } from '@/features/cooking/CookingRecipeCollection';
import { useRecipeStatuses } from '@/records/recipeStatus/store';
import { showAccount } from '@/records/account/shownAccount';
import { useCookingRecordStore, withChanges } from '@/records/cooking/cookingRecordStore';
import { AUTO_COOK_MAX_DISHES } from '@/records/cookingPlan/cookingAutoCookPlan';
import { useAutoCookPlanStore, useExplorePlanStore } from '@/records/cookingPlan/cookingAutoCookPlanStore';
import { useBackpack } from '@/records/inventory/backpackStore';
import { isZeroRareRecipe, RECIPES } from '@/catalog/recipes';
import { cookingDetails } from '@/catalog/handbookCooking';

/** 一道菜每个槽位的第一种候选各有 9 份，这道菜库存可做 */
function stockFor(recipeName: string): Inventory {
  return inventoryOf(Object.fromEntries(cookingDetails[recipeName]!.slotItems!.map((slot) => [slot[0], [9]])));
}

const cookable = RECIPES.find((recipe) => cookingDetails[recipe.name]?.slotItems?.length)!;
/** Nobody has looked at the ingredients of this account yet */
const nothingKnown = partlyKnown({}, { updated_at: null });
function has(key: string, inventory: Inventory, more: Partial<CookingRecord> = {}): void {
  const accounts = accountsOf(['CN:100001', 'CN:100002'], 'CN:100001');
  host.records.set(`cooking ${key}`, toldRecord(key, { cooking_level: null, recipes: {}, ...more } satisfies CookingRecord, { accounts }));
  host.records.set(`backpack ${key}`, toldRecord(key, { inventory }, { accounts }));
}

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root | null = null;

beforeEach(async () => {
  setLanguage('zh-CN');
  dom = makeWorkbenchDom();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', Object.assign(dom.document.defaultView, { innerWidth: 1200, innerHeight: 900 }));
  vi.stubGlobal('getComputedStyle', () => ({ getPropertyValue: () => '0px' }));
  const create = dom.document.createElement.bind(dom.document);
  dom.document.createElement = (tag: string) => {
    const el = create(tag);
    return Object.assign(el, { querySelector: (selector: string) => el.querySelectorAll(selector)[0] ?? null });
  };
  vi.stubGlobal('HTMLElement', WorkbenchElement);
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} });
  has('CN:100001', stockFor(cookable.name));
  has('CN:100002', nothingKnown);
  forget(useCookingRecordStore);
  forget(useBackpack);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  if (root) await React.act(async () => root!.unmount());
  root = null;
  vi.unstubAllGlobals();
  setLanguage('en-US');
});

const filtersButton = () =>
  dom.document.body.elements('button').find((button) => button.getAttribute('data-cooking-filters-toggle') != null);
const facet = (key: string, id?: string) =>
  dom.document.body.elements('button').find(el => el.getAttribute('data-facet') === key
    && (!id || el.getAttribute('data-value') === id));
const toggle = () => facet('stock');
const picked = (key: string) => dom.document.body.elements('button').find(el => el.getAttribute('data-remove-filter') === key);
const click = (element: WorkbenchElement) => React.act(async () => element.click());
async function dropdown(title: string) {
  const el = dom.document.body.elements('button').find(el => el.getAttribute('role') === 'combobox' && el.textContent === title);
  expect(el, title).toBeDefined();
  await click(Object.assign(el!, {
    getBoundingClientRect: () => ({ top: 100, bottom: 132, left: 20, right: 180, width: 160 }),
  }));
  return dom.document.body.elements().filter(el => el.getAttribute('role') === 'option');
}
const cards = () => dom.document.body.elements().filter((element) => element.getAttribute('data-cooking-card'));

describe('batch changes in the recipe progress dialog', () => {
  // Exercise the dialog with live account updates without rebuilding every recipe card on each click.
  // The filter tests below still open the dialog from the full workbench.
  function Collection() {
    const { owned } = useRecipeStatuses();
    return React.createElement(CookingRecipeCollection, { owned });
  }

  const account = 'CN:100001';
  const group = RECIPES.filter((r) => r.category === 'simple').map((r) => r.id);
  const basics = RECIPES.filter(isZeroRareRecipe).map((r) => r.id);
  const previous = [group[0], group[3], RECIPES.find((r) => !group.includes(r.id) && !isZeroRareRecipe(r))!.id];
  const stored = () => host.records.get('cooking ' + account) as CookingRecord;
  const items = () => new Set(stored().collected_recipes?.items);
  const buttons = () => dom.document.body.elements('button');
  const click = (button: WorkbenchElement) => React.act(async () => button.click());
  const open = () => click(buttons().find((b) => b.textContent.startsWith('食谱收集'))!);
  const category = () => buttons().find((b) => b.getAttribute('data-progress-batch') === '简单菜')!;
  const undo = () => buttons().find((b) => b.getAttribute('data-batch-action') === 'undo');
  const all = () => buttons().find((b) => b.getAttribute('data-progress-all') !== null)!;
  const basic = () => buttons().find((b) => b.getAttribute('data-progress-batch') === '全选零稀有基础菜')!;
  const clear = (button: WorkbenchElement) => React.act(async () => {
    const event = new WorkbenchEvent('contextmenu');
    event.button = 2;
    button.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
  });
  const init = async (ids = previous) => {
    has(account, inventoryOf(), { collected_recipes: { items: ids, updated_at: null } });
    host.change.mockReset().mockImplementation((name: string, key: string, changes: CookingChanges) => {
      if (name !== 'cooking' || key !== account) throw new Error('wrong account or record');
      const next = withChanges(stored(), changes);
      host.records.set('cooking ' + key, next);
      return next;
    });
    await React.act(async () => {
      await useCookingRecordStore.getState().load();
      root!.render(React.createElement(Collection));
    });
    await open();
  };

  it('selects only missing dishes and restores the original group at the same button in the open dialog', async () => {
    await init();
    expect(category().getAttribute('data-batch-action')).toBe('select');
    await click(category());
    expect(items()).toEqual(new Set([...previous, ...group]));
    expect(category().getAttribute('data-batch-action')).toBe('undo');
    await click(category());
    expect(items()).toEqual(new Set(previous));
    const delta = group.filter((id) => !previous.includes(id));
    expect(host.change.mock.calls).toEqual([true, false].map((on) => [
      'cooking', account, { collected_recipes: Object.fromEntries(delta.map((id) => [id, on])) },
    ]));
    expect(undo()).toBeUndefined();
  });

  it('keeps a later unrelated mark and the original basics when undoing the zero-rare batch', async () => {
    await init([basics[0]]);
    await click(basic());
    expect(items()).toEqual(new Set(basics));
    const later = previous[2];
    await React.act(async () => { await useCookingRecordStore.getState().change({ collected_recipes: { [later]: true } }); });
    expect(undo()).toBe(basic());
    await click(basic());
    expect(items()).toEqual(new Set([basics[0], later]));
  });

  it('clears just the marked items with a right click, then restores those items at the same location', async () => {
    await init();
    await clear(category());
    expect(items()).toEqual(new Set([previous[2]]));
    expect(undo()).toBe(category());
    expect(buttons().some(b => b.getAttribute('data-progress-undo') !== null)).toBe(false);
    await clear(category());
    expect(items()).toEqual(new Set(previous));
    await clear(all());
    expect(items().size).toBe(0);
    expect(undo()).toBe(all());
    await click(all());
    expect(items()).toEqual(new Set(previous));
  });

  it('does not clear a full category on left click, and never clears the whole book on a second left click', async () => {
    await init(group);
    await click(category());
    expect(host.change).not.toHaveBeenCalled();
    await click(all());
    expect(items().size).toBe(RECIPES.length);
    await click(all());
    expect(items()).toEqual(new Set(group));
    const appliance = buttons().find(b => b.getAttribute('data-progress-batch') === '煮锅')!;
    await clear(appliance);
    expect(items()).toEqual(new Set(RECIPES.filter(r => group.includes(r.id) && r.appliance !== 'pot').map(r => r.id)));
    await click(appliance);
    expect(items()).toEqual(new Set(group));
  });

  it('does not offer undo after a failed write and lets the user retry a failed undo', async () => {
    await init();
    host.change.mockImplementationOnce(() => { throw new Error('disk full'); });
    await click(category());
    expect(undo()).toBeUndefined();
    expect(items()).toEqual(new Set(previous));
    await click(category());
    host.change.mockImplementationOnce(() => { throw new Error('disk full'); });
    await click(undo()!);
    expect(items()).toEqual(new Set([...previous, ...group]));
    await click(undo()!);
    expect(items()).toEqual(new Set(previous));
  });

  it('forgets a previous undo after closing so a right click clears the group', async () => {
    await init();
    await click(category());
    await React.act(async () => dom.document.escape());
    await open();
    expect(category().getAttribute('data-batch-action')).toBe('select');
    await clear(category());
    expect(items()).toEqual(new Set(previous.filter(id => !group.includes(id))));
    await click(category());
    expect(items()).toEqual(new Set([...previous, ...group]));
  });

  it('never offers another account the undo action', async () => {
    await init();
    await click(category());
    await React.act(async () => showAccount('CN:100002'));
    await open();
    expect(undo()).toBeUndefined();
    await React.act(async () => showAccount(account));
    await open();
    expect(undo()).toBeUndefined();
    expect(items()).toEqual(new Set([...previous, ...group]));
    await clear(category());
    await click(undo()!);
    expect(items()).toEqual(new Set([...previous, ...group]));
    expect(host.change.mock.calls.map(([, key]) => key)).toEqual([account, account, account]);
  });
});

describe('the In stock filter across accounts', () => {
  // Switching accounts re-renders the entire recipe catalog twice under parallel CI load.
  it('turns itself off when the account shown has no inventory, so the list does not go blank', { timeout: 15000 }, async () => {
    await React.act(async () => root!.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => {} })));
    // 账号已读取但没勾选过，按页头计数显示。未同步过图鉴不等于全部都未烹饪。
    expect(facet('progress', 'missing')!.textContent.endsWith(String(RECIPES.length))).toBe(true);
    expect(facet('uncooked')!.textContent).toMatch(/0$/);
    // 展开更多筛选时，「库存可做」仍在状态行。
    await React.act(async () => filtersButton()!.click());
    await React.act(async () => toggle()!.click());
    expect(toggle()!.getAttribute('aria-pressed')).toBe('true');
    expect(cards().map((card) => card.getAttribute('data-cooking-card'))).toContain(cookable.id);
    expect(cards().length).toBeLessThan(RECIPES.length);

    await React.act(async () => showAccount('CN:100002'));
    expect(toggle()).toBeUndefined();
    expect(cards()).toHaveLength(RECIPES.length);

    await React.act(async () => showAccount('CN:100001'));
    expect(toggle()!.getAttribute('aria-pressed')).toBe('false');
  });
});

describe('the filters of the recipe list', () => {
  const button = (label: string) =>
    dom.document.body.elements('button').find(el => !el.getAttribute('data-facet') && el.textContent.trim().startsWith(label))!;
  const chip = (name: string) => name === 'uncollected' ? facet('progress', 'missing')! : facet(name)!;

  beforeEach(async () => {
    const [locked, pending, done] = RECIPES.filter((recipe) => recipe.category === 'simple');
    const entry = { source: 'manual' as const, updated_at: null };
    has('CN:100001', stockFor(cookable.name), {
      recipes: {
        [locked.id]: { state: 'locked', proficiency: null, ...entry },
        [pending.id]: { state: 'unlocked', proficiency: 0, ...entry },
        [done.id]: { state: 'unlocked', proficiency: 3, ...entry },
      },
      collected_recipes: { items: [done.id], updated_at: null },
    });
    await React.act(async () => root!.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => {} })));
    await click(filtersButton()!);
  });

  it('opens all recipes by appliance and category without disturbing the current filter', async () => {
    await click(chip('uncollected'));
    const before = cards().length;
    await click(button('食谱收集'));
    const dialog = dom.document.body.elements().find(el => el.getAttribute('data-cooking-collection') !== null)!;
    const bars = dialog.elements().filter(el => el.getAttribute('role') === 'progressbar');
    expect(bars).toHaveLength(11);
    expect(bars.reduce((n, bar) => n + Number(bar.getAttribute('aria-valuemax')), 0)).toBe(2 * RECIPES.length);
    expect(bars.reduce((n, bar) => n + Number(bar.getAttribute('aria-valuenow')), 0)).toBe(2);
    expect(dialog.elements('button').some(el => el.getAttribute('aria-label')?.includes('简单菜'))).toBe(true);
    await click(dom.document.body.elements('button').find(el => el.getAttribute('aria-label') === '关闭')!);
    expect(dom.document.body.elements().some(el => el.getAttribute('data-cooking-collection') !== null)).toBe(false);
    expect(cards()).toHaveLength(before);
    expect(chip('uncollected').getAttribute('aria-pressed')).toBe('true');
  });

  it('keeps status, dropdowns and longer lists separate, with one editor per field', () => {
    const fields = (name: string) => dom.document.body.querySelectorAll('[' + name + ']').map(el => el.getAttribute(name));
    expect(fields('data-filter-group')).toEqual(['quality', 'appliance', 'proficiency', 'unlock', 'diet']);
    expect(fields('data-filter-row')).toEqual(['buff', 'level', 'dish', 'ingredient', 'item']);
    const status = dom.document.body.querySelectorAll('[data-handbook-status]')[0];
    expect(status.elements('button').map(el => el.getAttribute('data-facet')))
      .toEqual(['progress', 'progress', 'stock', 'uncooked', 'explore', 'ordinary']);
  });

  it('shows on each status chip how many dishes it leaves', { timeout: 15000 }, async () => {
    const buttons = dom.document.body.elements('button');
    expect(buttons.filter(el => el.getAttribute('data-facet') === 'stock')).toHaveLength(1);
    expect(buttons.filter(el => el.getAttribute('data-facet') === 'progress').map(el => el.getAttribute('data-value')))
      .toEqual(['missing', 'owned']);
    for (const name of ['stock', 'uncollected', 'uncooked', 'explore']) {
      const count = Number(chip(name).textContent.match(/\d+$/)![0]);
      await click(chip(name));
      expect(count, name).toBeGreaterThan(0);
      expect(cards(), name).toHaveLength(count);
      await click(chip(name));
    }
  });

  it('keeps five proficiency levels and no tier in one dropdown, even for empty options', async () => {
    const options = await dropdown(i18n.t('cookingWorkbench.proficiencyFilter'));
    expect(options).toHaveLength(8);
    expect(dom.document.body.textContent).not.toContain('filters.');
    expect(options[0].textContent).toBe(i18n.t('handbook.labels.any'));
    expect(options[1].textContent).toBe(i18n.t('filters.editSelection'));
    const noTier = options.find(el => el.textContent.includes(i18n.t('filters.unrecorded')))!;
    expect(noTier.textContent).toContain('(0)');
    await click(noTier);
    expect(cards()).toHaveLength(0);
    await click(picked('proficiency')!);
    expect(cards()).toHaveLength(RECIPES.length);
  });

  it('pauses record filters after a read fails and resumes with the same selection', async () => {
    await click(chip('explore'));
    const found = cards().map(card => card.getAttribute('data-cooking-card'));
    expect(found.length).toBeGreaterThan(0);
    const { record } = useCookingRecordStore.getState();
    await React.act(async () => useCookingRecordStore.setState({ record: null, error: 'cannot read' }));
    expect(picked('explore')).toBeDefined();
    expect(cards()).toHaveLength(0);
    expect(dom.document.body.querySelectorAll('[data-explore-add-all]')).toHaveLength(0);
    await React.act(async () => useCookingRecordStore.setState({ record, error: null }));
    expect(cards().map(card => card.getAttribute('data-cooking-card'))).toEqual(found);
  });

  it('keeps the in-stock filter while the backpack is unreadable, distinct from the absence of stock records', async () => {
    await click(toggle()!);
    const found = cards().map(card => card.getAttribute('data-cooking-card'));
    const { record } = useBackpack.getState();
    await React.act(async () => useBackpack.setState({ record: null, error: 'cannot read' }));
    expect(picked('stock')).toBeDefined();
    expect(dom.document.body.querySelectorAll('[data-filter-waiting]')).toHaveLength(1);
    expect(cards()).toHaveLength(0);
    // A damaged ingredient section can be reported even though the rest of the backpack was read.
    const damaged = { ...record!, inventory: { ...record!.inventory, unreadable: ['ingredients'] as const } };
    await React.act(async () => useBackpack.setState({ record: damaged, error: null }));
    expect(picked('stock')).toBeDefined();
    expect(cards()).toHaveLength(0);
    expect(dom.document.body.querySelectorAll('[data-filter-waiting]')).toHaveLength(1);
    await React.act(async () => useBackpack.setState({ record, error: null }));
    expect(cards().map(card => card.getAttribute('data-cooking-card'))).toEqual(found);
  });

  it('counts only panel fields, keeps all chips across tabs and clears the selection at once', { timeout: 15000 }, async () => {
    await click(chip('uncollected'));
    const quality = await dropdown(i18n.t('cookingWorkbench.quality'));
    await click(quality.find(el => el.textContent.startsWith('金色'))!);
    await click(filtersButton()!);
    const gold = RECIPES.filter((recipe) => recipe.quality === 'gold').length;
    expect(filtersButton()!.textContent).not.toMatch(/\d/);
    expect(picked('progress')).toBeDefined();
    expect(picked('quality')).toBeDefined();
    expect(cards()).toHaveLength(gold);
    await click(button('库存'));
    expect(cards()).toHaveLength(0);
    await click(button('料理图鉴'));
    expect(cards()).toHaveLength(gold);
    await click(filtersButton()!);
    await click(facet('buff')!);
    await click(filtersButton()!);
    expect(filtersButton()!.textContent).toMatch(/1$/);
    expect(picked('buff')).toBeDefined();
    const snapshot = cards().map(card => card.getAttribute('data-cooking-card'));
    await click(dom.document.body.querySelectorAll('[data-clear-filters]')[0]);
    expect(cards()).toHaveLength(RECIPES.length);
    expect(filtersButton()!.textContent).not.toMatch(/\d/);
    await React.act(async () => toast.success.mock.lastCall![1].action.onClick());
    expect(cards().map(card => card.getAttribute('data-cooking-card'))).toEqual(snapshot);
    expect(picked('buff')).toBeDefined();
    expect(picked('quality')).toBeDefined();
    expect(picked('progress')).toBeDefined();
  });
});

// Renders the real catalog and its plan buttons through two changes to the exploration list.
it('only offers the recipes that still fit and leaves the cooking plan alone', { timeout: 30_000 }, async () => {
  has('CN:100001', nothingKnown, { cooking_level: 1 });
  const cooking = useAutoCookPlanStore.getState().plan;
  const explore = useExplorePlanStore.getState();
  const previous = explore.plan;
  explore.clear();
  try {
    await React.act(async () => root!.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => {} })));
    await React.act(async () => filtersButton()!.click());
    await click(facet('explore')!);
    const ids = cards().map((card) => card.getAttribute('data-cooking-card')!);
    expect(ids.length).toBeGreaterThan(AUTO_COOK_MAX_DISHES);
    const add = () => dom.document.body.elements().find((element) => element.getAttribute('data-explore-add-all') != null)!.elements('button')[0];
    expect(add().textContent).toContain(`（${AUTO_COOK_MAX_DISHES} 道）`);
    await React.act(async () => explore.atLeast(ids.slice(0, AUTO_COOK_MAX_DISHES - 1).map((recipe) => ({ recipe }))));
    expect(add().textContent).toContain('（1 道）');
    await React.act(async () => add().click());
    expect(add().getAttribute('disabled')).not.toBeNull();
    expect(add().textContent).toContain('（0 道）');
    expect(useExplorePlanStore.getState().plan.entries.map(({ recipe }) => recipe)).toEqual(ids.slice(0, AUTO_COOK_MAX_DISHES));
    expect(useAutoCookPlanStore.getState().plan).toBe(cooking);
  } finally {
    await React.act(async () => useExplorePlanStore.setState({ plan: previous }));
  }
});

it('offers no recipes to explore as long as the cooking record was not read', { timeout: 15000 }, async () => {
  host.records.delete('cooking CN:100001');
  await React.act(async () => root!.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => {} })));
  await React.act(async () => filtersButton()!.click());
  expect(facet('progress', 'missing')).toBeUndefined();
  expect(facet('explore')).toBeUndefined();
  expect(picked('explore')).toBeUndefined();
  expect(cards()).toHaveLength(RECIPES.length);
  expect(dom.document.body.elements().some((element) => element.getAttribute('data-explore-add-all') != null)).toBe(false);
});
