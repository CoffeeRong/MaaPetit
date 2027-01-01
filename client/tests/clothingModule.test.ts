import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n, { setLanguage } from '@/i18n';
import { CLOTHING_GROUPS, clothingCatalog } from '@/catalog/clothingCatalog';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { livingItemName, livingLabel } from '@/catalog/livingCatalog';
import { browseLiving } from '@/records/living';
import { emptySelection, replaceRow } from '@/records/handbookFilters';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

const toastMock = vi.hoisted(() => Object.assign(vi.fn(), { dismiss: vi.fn() }));
const dropdowns = vi.hoisted(() => new Map<string, { value: string; onChange: (value: string) => void }>());
vi.mock('sonner', () => ({ toast: toastMock }));
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/components/ui/SelectDropdown', async (original) => ({
  ...(await original<object>()),
  SelectDropdown: (props: { ariaLabel: string; value: string; onChange: (value: string) => void }) => {
    dropdowns.set(props.ariaLabel, props);
    return null;
  },
}));
vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/marksHost')).withMarks(await original<object>()));

import { ClothingWorkbenchModal } from '@/features/furniture-clothing/ClothingWorkbenchModal';

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;

beforeEach(async () => {
  setLanguage('zh-CN');
  toastMock.mockClear();
  dropdowns.clear();
  dom = makeWorkbenchDom();
  freshMarks();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
});

const render = (node: React.ReactNode) => React.act(async () => root.render(node));
const elements = () => dom.document.body.elements() as WorkbenchElement[];
const buttons = () => elements().filter((el) => el.tagName.toLowerCase() === 'button');
const click = (element: WorkbenchElement) => React.act(async () => element.click());

describe('clothing module groups and catalog mapping', () => {
  it('maps all 16 clothing slots into 4 groups', () => {
    expect(CLOTHING_GROUPS.map((group) => group.id)).toEqual(['wear', 'accessories', 'looks', 'tools']);
    const allSlots = CLOTHING_GROUPS.flatMap((group) => group.kinds);
    expect(allSlots).toHaveLength(16);
    expect(new Set(allSlots).size).toBe(16);

    const boots = clothingCatalog.byId.get('60270')!;
    expect(boots).toMatchObject({ name: '黑色马丁靴', kind: 'footwear', styles: ['帅气'] });
    for (const group of ['looks', 'tools']) {
      const selection = replaceRow(replaceRow(emptySelection(), 'category', [group]), 'style', ['帅气']);
      expect(browseLiving(clothingCatalog, selection, '', 'zh-CN', 'default', new Set(), null, null).found).toEqual([]);
    }

    // Non-Chinese labels for item 60270, slot and style.
    expect(/[\u4e00-\u9fff]/.test(livingItemName(boots, 'en-US'))).toBe(false);
    expect(/[\u4e00-\u9fff]/.test(livingLabel(clothingCatalog.kindName(boots.kind), 'en-US'))).toBe(false);
    expect(/[\u4e00-\u9fff]/.test(livingLabel('帅气', 'en-US'))).toBe(false);
  });
});

describe('clothing workbench group/slot/style flow and furniture isolation', () => {
  it('clears footwear when moving to accessories, handles empty style groups, and isolates progress from furniture', async () => {
    marksHost.mark(furnitureCatalog.id, ['1753']);
    await render(React.createElement(ClothingWorkbenchModal, { open: true, variant: 'page', onClose: vi.fn() }));

    const facet = (key: string, value: string) => buttons().find(btn =>
      btn.getAttribute('data-facet') === key && btn.getAttribute('data-value') === value);
    const chip = (key: string) => buttons().find(btn => btn.getAttribute('data-remove-filter') === key);
    await click(facet('category', 'wear')!);
    await React.act(async () => dropdowns.get(i18n.t('filters.kind'))!.onChange('footwear'));
    expect(dropdowns.has(i18n.t('filters.sub'))).toBe(true);
    expect(elements().map(el => el.getAttribute('data-filter-group')).filter(Boolean))
      .toEqual(['quality', 'kind', 'size']);
    const group = elements().find(el => el.getAttribute('data-filter-group') === 'kind')!;
    expect(group).toBeDefined();
    await click(buttons().find(btn => btn.getAttribute('data-living-filters-toggle') !== null)!);
    await click(facet('style', '帅气')!);
    expect(elements().some(el => el.getAttribute('data-living-card') === '60270')).toBe(true);

    // Accessories have six types, so the group moves into More. The incompatible subtype clears, style stays.
    await click(facet('category', 'accessories')!);
    expect(chip('kind')).toBeUndefined();
    expect(chip('style')?.getAttribute('data-value')).toBe('帅气');
    expect(elements().some(el => el.getAttribute('data-filter-row') === 'kind')).toBe(true);
    const styledAccessoryCards = elements().filter(el => el.getAttribute('data-living-card') !== null);
    expect(styledAccessoryCards.length).toBeGreaterThan(0);
    expect(styledAccessoryCards.some(el => el.getAttribute('data-living-card') === '60270')).toBe(false);

    // The now-empty category reappears when the style is cleared.
    expect(facet('category', 'looks')).toBeUndefined();
    await click(facet('style', '帅气')!);
    await click(facet('category', 'looks')!);
    const looksCard = elements().find((el) => el.getAttribute('data-living-card') !== null)!;
    const itemId = looksCard.getAttribute('data-living-card')!;

    // Marking and undoing clothing progress never modifies furniture progress.
    await click(looksCard.elements('button').find((el) => el.getAttribute('data-collect-icon') !== null)!);
    expect(marksHost.marked(clothingCatalog.id)).toEqual([itemId]);
    expect(marksHost.marked(furnitureCatalog.id)).toEqual(['1753']);

    const undo = toastMock.mock.calls.at(-1)?.[1]?.action?.onClick as (() => void) | undefined;
    expect(undo).toBeTypeOf('function');
    await React.act(async () => undo!());
    expect(marksHost.marked(clothingCatalog.id)).toEqual([]);
    expect(marksHost.marked(furnitureCatalog.id)).toEqual(['1753']);
  });
});
