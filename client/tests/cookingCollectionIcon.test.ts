import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguage } from '@/i18n';
import type { CookingChanges, CookingRecord } from '@/records/cooking/cookingRecord';
import { forget, toldRecord } from './stubs/accountRecord';
import { inventoryOf } from './stubs/inventory';
import { makeWorkbenchDom, WorkbenchElement } from './stubs/workbenchDom';

const save = vi.fn((name: string, key: string, changes: CookingChanges) => {
  record = withChanges(record, changes);
  return toldRecord(key, record);
});
vi.mock('@/utils/hostClient', async () => (await import('./stubs/accountRecord')).withRecords({
  read: (name) => toldRecord('CN:100001', name === 'backpack' ? { inventory: inventoryOf() } : record),
  change: (name, key, changes) => save(name, key, changes),
}));
vi.mock('@/components/items/HandbookItemIcon', async () => {
  const { createElement } = await import('react');
  return {
    HandbookItemIcon: ({ name, className }: { name: string; className?: string }) =>
      createElement('i', { 'data-icon': name, className }),
  };
});

import { RecipeList } from '@/features/cooking/RecipeCards';
import { CookingWorkbenchModal } from '@/features/cooking/CookingWorkbenchModal';
import { useCookingRecordStore, withChanges } from '@/records/cooking/cookingRecordStore';
import { useBackpack } from '@/records/inventory/backpackStore';
import { NO_STATUS_CATEGORIES } from '@/records/recipeStatus/recipeStatus';
import { RECIPES } from '@/catalog/recipes';

const [locked, unlocked, unknown] = RECIPES.filter((recipe) => !NO_STATUS_CATEGORIES.has(recipe.category));
const notApplicable = RECIPES.find((recipe) => NO_STATUS_CATEGORIES.has(recipe.category))!;
const initial: CookingRecord = {
  cooking_level: null,
  collected_recipes: { items: [locked.id, notApplicable.id], updated_at: null },
  recipes: {
    [locked.id]: { state: 'locked', proficiency: null, source: 'manual', updated_at: null },
    [unlocked.id]: { state: 'unlocked', proficiency: 2, source: 'scan', updated_at: null },
  },
};
let record: CookingRecord;

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root | null = null;

beforeEach(async () => {
  record = structuredClone(initial);
  save.mockClear();
  setLanguage('zh-CN');
  dom = makeWorkbenchDom();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('HTMLElement', WorkbenchElement);
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} });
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

const open = () => React.act(async () => root!.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => {} })));
const buttons = () => dom.document.body.elements('button');
const click = (button: WorkbenchElement) => React.act(async () => button.click());
const dish = (id: string) => dom.document.body.elements('article').find((e) =>
  e.getAttribute('data-cooking-card') === id || e.getAttribute('data-cooking-list-row') === id)!;
const icon = (id: string) => dish(id).elements('button').find((e) => e.getAttribute('data-collect-icon') !== null)!;

describe('the collection icon on a recipe', () => {
  it('reads the album independently of locked, mastered, unknown and N/A recipe status', { timeout: 15000 }, async () => {
    await open();
    expect([locked, unlocked, unknown, notApplicable].map(({ id }) => icon(id).getAttribute('data-collect-icon')))
      .toEqual(['yes', 'no', 'no', 'yes']);
    expect(dish(locked.id).textContent).toContain('未解锁');
    expect(dish(unlocked.id).textContent).toContain('掌握');
    expect(dish(unknown.id).textContent).toContain('待确认');
    expect(dish(notApplicable.id).textContent).toContain('不适用');
    expect(dom.document.body.textContent).toContain('亮着是已收集，点图标切换');
    expect(save).not.toHaveBeenCalled();
  });

  it('keeps proficiency earned without cooking when marking on the grid and unmarking on the list', async () => {
    await open();
    // A recipe card can raise proficiency before the dish has ever been cooked.
    expect(dish(unlocked.id).textContent).toContain('掌握');
    expect(dish(unlocked.id).textContent).not.toContain('未烹饪');
    await click(icon(unlocked.id));
    expect(icon(unlocked.id).getAttribute('aria-pressed')).toBe('true');
    expect(dish(unlocked.id).textContent).toContain('掌握');
    expect(dish(unlocked.id).textContent).not.toContain('未烹饪');
    await click(buttons().find((b) => b.getAttribute('aria-label') === '列表')!);
    expect(dish(unlocked.id).getAttribute('data-cooking-list-row')).toBe(unlocked.id);
    expect(icon(unlocked.id).getAttribute('data-collect-icon')).toBe('yes');
    await click(icon(unlocked.id));
    expect(icon(unlocked.id).getAttribute('data-collect-icon')).toBe('no');
    expect(dish(unlocked.id).textContent).toContain('掌握');
    expect(dish(unlocked.id).textContent).not.toContain('未烹饪');
    expect(save.mock.calls).toEqual([true, false].map((on) =>
      ['cooking', 'CN:100001', { collected_recipes: { [unlocked.id]: on } }]));
    expect(record).toEqual(initial);
    await click(dish(unlocked.id).elements('button').find((b) => b.textContent === unlocked.name)!);
    const detail = dom.document.body.elements().find((item) => item.getAttribute('role') === 'dialog' && item.textContent.includes('已解锁 · 掌握'))!;
    expect(detail.textContent).not.toContain('未烹饪');
    await click(buttons().find((b) => b.textContent === '标记图鉴已收集')!);
    expect(record.collected_recipes?.items).toContain(unlocked.id);
    expect(record.recipes).toEqual(initial.recipes);
  });

  it('keeps the Not cooked filter for both pending and uncollected dishes without adding a badge', async () => {
    record.recipes[unknown.id] = { state: 'unlocked', proficiency: 0, source: 'manual', updated_at: null };
    record.collected_recipes = { items: [locked.id, unknown.id], updated_at: null };
    await open();
    await click(buttons().find((b) => b.getAttribute('data-cooking-filters-toggle') !== null)!);
    const filter = () => buttons().find((b) => b.getAttribute('data-cooking-toggle') === 'uncooked')!;
    expect(filter().textContent).toContain('未烹饪');
    await click(filter());
    expect(filter().getAttribute('aria-pressed')).toBe('true');
    expect(dish(locked.id)).toBeUndefined();
    expect(icon(unknown.id).getAttribute('aria-pressed')).toBe('true');
    expect(dish(unknown.id).textContent).toContain('待掌握');
    expect(dish(unlocked.id).textContent).toContain('掌握');
    expect(dish(notApplicable.id).textContent).toContain('不适用');
    for (const id of [unknown.id, unlocked.id, notApplicable.id]) {
      expect(dish(id).textContent).not.toContain('未烹饪');
    }
    await click(icon(unlocked.id));
    expect(dish(unlocked.id)).toBeUndefined();
    expect(dish(unknown.id).textContent).toContain('待掌握');
    expect(record.recipes[unlocked.id]).toEqual(initial.recipes[unlocked.id]);
  });

  it('can start the first collection without creating a recipe entry, then returns to automatic status', async () => {
    record.collected_recipes = null;
    await open();
    expect(icon(unknown.id).getAttribute('data-collect-icon')).toBe('no');
    await click(icon(unknown.id));
    expect(dish(unknown.id).textContent).toContain('已解锁');
    await click(icon(unknown.id));
    expect(dish(unknown.id).textContent).toContain('待确认');
    expect(record.recipes).toEqual(initial.recipes);
  });

  it('restores the icon and keeps the manual status if the mark cannot be saved', async () => {
    await open();
    save.mockImplementationOnce(() => { throw new Error('disk full'); });
    await click(icon(locked.id));
    expect(save).toHaveBeenCalledOnce();
    expect(icon(locked.id).getAttribute('aria-pressed')).toBe('true');
    expect(dish(locked.id).textContent).toContain('未解锁');
    expect(record).toEqual(initial);
  });

  it('disables the icon while the account record is unavailable', async () => {
    const onToggle = vi.fn();
    await React.act(async () => root!.render(React.createElement(RecipeList, {
      recipes: [unlocked], onOpen: vi.fn(), collection: { owned: null, onToggle },
    })));
    const button = icon(unlocked.id);
    expect(button.getAttribute('data-collect-icon')).toBe('unknown');
    expect(button.getAttribute('aria-pressed')).toBeNull();
    expect(button.getAttribute('disabled')).not.toBeNull();
    await click(button);
    expect(onToggle).not.toHaveBeenCalled();
  });
});
