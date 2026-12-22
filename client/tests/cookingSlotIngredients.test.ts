import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguage } from '@/i18n';
import { makeWorkbenchDom } from './stubs/workbenchDom';

vi.mock('react-dom', async (actual) => ({ ...(await actual<typeof import('react-dom')>()), createPortal: (node: React.ReactNode) => node }));
// The test DOM has no layout: the menu is placed at once.
vi.mock('@/components/ui/SelectDropdown', () => ({
  useDropdownPosition: ({ open }: { open: boolean }) => ({
    position: open ? { top: 0, left: 0, width: 240, maxHeight: 340, placement: 'bottom' } : null,
    hasWallpaper: false,
    portalZClass: '',
  }),
}));

import { CookingSlotIngredients, type SlotIngredientOption } from '@/components/CookingSlotIngredients';

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;

beforeEach(async () => {
  setLanguage('zh-CN');
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
  setLanguage('en-US');
});

const options: SlotIngredientOption[] = [
  { id: 'a', name: '鲑鱼', stock: 12 },
  { id: 'b', name: '黄脚立', stock: 5 },
  { id: 'c', name: '香鱼', stock: 0 },
];
const elements = () => dom.document.body.elements();
const trigger = () => elements().find((element) => element.getAttribute('data-slot-ingredients') !== null)!;
const option = (id: string) => elements().find((element) => element.getAttribute('data-slot-ingredient') === id);
const click = (element: { click: () => void }) => React.act(async () => element.click());

/** The picker with its value kept, as the plan list does. */
function Harness({ initial, onChange, list = options }: { initial: string[]; onChange: (ids: string[]) => void; list?: SlotIngredientOption[] }) {
  const [value, setValue] = React.useState(initial);
  return React.createElement(CookingSlotIngredients, {
    value, options: list, autoLabel: '游戏自动放', ariaLabel: '鱼类用的食材',
    onChange: (ids: string[]) => { onChange(ids); setValue(ids); },
  });
}

describe('the ingredients of one slot', () => {
  it('stays open while several are checked, and says how many and how much in all', async () => {
    const onChange = vi.fn();
    await React.act(async () => root.render(React.createElement(Harness, { initial: [], onChange })));
    expect(trigger().textContent).toContain('游戏自动放');
    await click(trigger());
    await click(option('a')!);
    expect(trigger().textContent).toContain('鲑鱼（可用 12）');
    await click(option('b')!);
    expect(option('b')!.getAttribute('aria-checked')).toBe('true');
    expect(trigger().textContent).toContain('2 种食材（共可用 17）');
    await click(option('a')!);
    expect(onChange.mock.calls.map(([ids]) => ids)).toEqual([['a'], ['a', 'b'], ['b']]);
    // Back to the game's choice: nothing chosen, and the menu closes.
    await click(option('')!);
    expect(onChange).toHaveBeenLastCalledWith([]);
    expect(option('a')).toBeUndefined();
  });

  it('gives no totals without an inventory record, and a search box only for long lists', async () => {
    const list = Array.from({ length: 9 }, (_, index) => ({ id: String(index), name: `食材${index}` }));
    const search = () => elements().filter((element) => element.tagName.toLowerCase() === 'input');
    await React.act(async () => root.render(React.createElement(Harness, { initial: ['1', '2'], onChange: () => {}, list })));
    expect(trigger().textContent).toContain('2 种食材');
    expect(trigger().textContent).not.toContain('可用');
    await click(trigger());
    expect(search()).toHaveLength(1);
    await React.act(async () => search()[0].input('食材7'));
    expect(elements().filter((element) => element.getAttribute('data-slot-ingredient')).map((element) => element.getAttribute('data-slot-ingredient')))
      .toEqual(['7']);
  });
});
