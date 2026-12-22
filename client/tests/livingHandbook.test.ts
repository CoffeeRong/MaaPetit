import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clothingCatalog } from '@/utils/clothingCatalog';
import { furnitureCatalog } from '@/utils/furnitureCatalog';
import type { LivingCatalog } from '@/utils/livingCatalog';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

/** What useDeferredValue still gives, when set. */
const lag = vi.hoisted(() => ({ shown: undefined as string | undefined }));
vi.mock('react', async (original) => ({
  ...(await original<typeof import('react')>()),
  useDeferredValue: (value: unknown) => lag.shown ?? value,
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}(${Object.entries(params).map(([k, v]) => `${k}=${String(v)}`).join(',')})` : key,
    i18n: { language: 'zh-CN', resolvedLanguage: 'zh-CN' },
  }),
}));
vi.mock('@/components/handbook/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));

import { LivingCard } from '@/components/living/LivingCard';
import { LivingHandbook } from '@/components/living/LivingHandbook';
import { LivingDetail } from '@/components/living/LivingDetail';

const byName = (catalog: LivingCatalog, name: string) => catalog.items.find((item) => item.name === name)!;
let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;

beforeEach(async () => {
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});
afterEach(async () => {
  lag.shown = undefined;
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
});

const render = (node: React.ReactNode) => React.act(async () => root.render(node));
const elements = () => dom.document.body.elements() as WorkbenchElement[];
const buttons = () => elements().filter((element) => element.tagName.toLowerCase() === 'button');
const button = (text: string) => buttons().find((element) => element.textContent.includes(text))!;
const click = (element: WorkbenchElement) => React.act(async () => element.click());

describe('the detail of an item', () => {
  const detail = async (catalog: LivingCatalog, name: string, owned: string[] = []) => {
    const calls = { onToggle: vi.fn(), onOpen: vi.fn(), onSearchAggregator: vi.fn(), onJumpToNeighbor: vi.fn() };
    await render(React.createElement(LivingDetail, { catalog, item: byName(catalog, name), owned: new Set(owned), ...calls }));
    return calls;
  };

  it('lists the materials of a crafted piece and its set with the progress', async () => {
    const chair = byName(furnitureCatalog, '灿烂月亮椅');
    const calls = await detail(furnitureCatalog, '灿烂月亮椅', [String(chair.id)]);
    const text = dom.document.body.textContent;
    expect(text).toContain('handbook.living.craft陨星矿石 ×10');
    expect(text).toContain('完成相关备忘事项');
    expect(text).toContain(`handbook.collectedCount(count=1,total=${furnitureCatalog.sets.get('灿烂星')!.length})`);
    expect(button('handbook.living.findSeller')).toBeUndefined(); // no shop sells it
    await click(button('灿烂星双人椅'));
    expect(calls.onOpen).toHaveBeenCalledWith(String(byName(furnitureCatalog, '灿烂星双人椅').id));
    await click(button('handbook.labels.owned'));
    expect(calls.onToggle).toHaveBeenCalledWith(String(chair.id));
  });

  it('searches the aggregator for what the shop sells, by its Chinese name', async () => {
    const calls = await detail(furnitureCatalog, '布艺小方凳');
    expect(dom.document.body.textContent).toContain('handbook.coinsAmount(price=220)');
    await click(button('handbook.living.findSeller'));
    expect(calls.onSearchAggregator).toHaveBeenCalledWith('布艺小方凳');
  });

  it('shows a price in its own currency and opens a neighbor', async () => {
    const calls = await detail(clothingCatalog, '露草农服');
    expect(dom.document.body.textContent).toContain('络米电视购1500 络米足迹');
    const neighbors = elements().filter((element) => element.tagName.toLowerCase() === 'dd').at(-1)!;
    await click(neighbors.elements('button')[0]);
    expect(calls.onJumpToNeighbor).toHaveBeenCalledTimes(1);
  });
});

it('marks nothing in bulk while the list has not caught up with the search box', async () => {
  // Review of #1479: the results lag behind the typing, and the button acts on the results.
  lag.shown = '';
  await render(React.createElement(LivingHandbook, { catalog: furnitureCatalog, title: '家具', browseLabel: '图鉴', pillLabel: '家具', open: true, variant: 'page' }));
  const batch = () => elements().find((element) => element.getAttribute('data-testid') === 'handbook-batch-mark-btn')!;
  const search = (text: string) => React.act(async () => elements().find((element) => element.localName === 'input')!.input(text));
  expect(batch().getAttribute('disabled')).toBeNull();
  await search('椅');
  expect(batch().getAttribute('disabled')).not.toBeNull();
  lag.shown = '椅子';
  await search('椅子');
  expect(batch().getAttribute('disabled')).toBeNull();
});

it('a card toggles by its icon and opens by its name', async () => {
  const item = byName(clothingCatalog, '露草农服');
  const calls = { onOpen: vi.fn(), onToggle: vi.fn() };
  await render(React.createElement(LivingCard, { catalog: clothingCatalog, item, checked: false, layout: 'grid', ...calls }));
  await click(elements().find((element) => element.getAttribute('data-collect-icon') === 'no')!);
  expect(calls.onToggle).toHaveBeenCalledWith(String(item.id));
  expect(calls.onOpen).not.toHaveBeenCalled();
  await click(button('露草农服'));
  expect(calls.onOpen).toHaveBeenCalledWith(String(item.id));
});
