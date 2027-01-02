import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SelectDropdownProps } from '@/components/ui/SelectDropdown';
import type { Wish, WishChanges } from '@/records/wishlist/wishlist';
import { useCraftQueueStore } from '@/records/craftQueue/store';
import { useBackpack } from '@/records/inventory/store';
import { afterScans, inventoryOf } from './stubs/inventory';
import { readRecord } from './stubs/accountRecord';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }));
vi.mock('sonner', () => ({ toast }));
const disk = vi.hoisted(() => ({ wishes: {} as Record<string, Wish>, fail: false, writes: [] as unknown[], reading: Promise.resolve() as Promise<unknown> }));
vi.mock('@/utils/hostClient', async (original) => {
  const real = await original<typeof import('@/utils/hostClient')>();
  const { withMarks } = await import('./stubs/marksHost');
  const { askedRecord } = await import('./stubs/accountRecord');
  const view = (key: string) => ({ account_key: key, accounts: [], wishes: structuredClone(disk.wishes) });
  return withMarks({
    ...real,
    watchJournal: () => () => {},
    apiGet: async (path: string) => {
      const { record, accountKey } = askedRecord(path);
      return record === 'wishlist' ? disk.reading.then(() => view(accountKey ?? 'CN:1')) : real.apiGet(path);
    },
    apiPost: async (path: string, body: { record?: string; accountKey: string; changes: WishChanges }) => {
      if (body.record !== 'wishlist') return real.apiPost(path, body);
      if (disk.fail) throw new Error('磁盘已满');
      disk.writes.push([body.accountKey, body.changes]);
      for (const [id, change] of Object.entries(body.changes)) {
        if (change) disk.wishes[id] = change;
        else delete disk.wishes[id];
      }
      return view(body.accountKey);
    },
  });
});
vi.mock('react-i18next', async (original) => ({
  ...await original<object>(),
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}(${Object.entries(params).map(([k, v]) => `${k}=${String(v)}`).join(',')})` : key,
    i18n: { language: 'zh-CN', resolvedLanguage: 'zh-CN' },
  }),
}));
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/components/items/AlbumControls', () => ({ AlbumControls: () => null }));
vi.mock('@/components/ui/PageFrame', async (original) => ({
  ...await original<object>(),
  PageHeaderTabs: ({ items, onSelect }: { items: { id: string; content: React.ReactNode }[]; onSelect: (id: string) => void }) =>
    items.map(({ id, content }) => React.createElement('button', { key: id, 'data-tab': id, onClick: () => onSelect(id) }, content)),
}));
vi.mock('@/components/ui/SelectDropdown', () => ({
  SelectDropdown: ({ ariaLabel, options, onChange }: SelectDropdownProps) =>
    React.createElement('div', { 'data-select': ariaLabel }, options.map((option) =>
      React.createElement('button', { key: option.value, 'data-option': option.value, onClick: () => onChange(option.value) }, option.label))),
}));

import { ClothingWorkbenchModal } from '@/features/furniture-clothing/ClothingWorkbenchModal';
import { FurnitureWorkbenchModal } from '@/features/furniture-clothing/FurnitureWorkbenchModal';
import { removeWishes, useWishlistStore } from '@/records/wishlist/wishlistStore';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { clothingCatalog } from '@/catalog/clothingCatalog';
import { groupWishes, wishGroups, wishMaterials, wishPrices } from '@/records/wishlist';
import { livingNeed } from '@/records/living';

const byName = (name: string) => furnitureCatalog.items.find((item) => item.name === name)!;
const id = (name: string) => String(byName(name).id);
const BENCH = '公园长凳'; // the shop sells it
const POST = '桃林侠风木人桩'; // crafted from 树胶 ×3 and 碎木 ×10
const BOTH = '旷野木栅栏'; // crafted or bought
const store = () => useWishlistStore.getState();

beforeEach(() => {
  disk.wishes = {};
  disk.fail = false;
  disk.writes = [];
  useWishlistStore.setState(useWishlistStore.getInitialState(), true);
  freshMarks();
  Object.assign(marksHost, { active: 'CN:1', accounts: ['CN:1'] });
});

describe('the sums of the wishlist', () => {
  it('splits the pieces by how to get them and adds up materials and coins', () => {
    const groups = groupWishes(furnitureCatalog, {
      [id(BENCH)]: { count: 3 }, [id(POST)]: { count: 2 }, [id(BOTH)]: { count: 1 }, 999999999: { count: 1 },
    });
    expect(groups.glenn.map((row) => row.item.name)).toEqual([BENCH]);
    expect(groups.craft.map((row) => row.item.name).sort()).toEqual([BOTH, POST].sort());
    expect(wishPrices('glenn', groups.glenn)).toEqual([{ currency: '碎钱', amount: 900 }]);
    expect(wishPrices('craft', groups.craft)).toEqual([]);
    const post = wishMaterials(furnitureCatalog, groups.craft.filter((row) => row.item.name === POST));
    expect(post).toEqual([{ name: '碎木', count: 20 }, { name: '树胶', count: 6 }]);
    const bought = groupWishes(furnitureCatalog, { [id(BOTH)]: { count: 1, way: 'glenn' } });
    expect([bought.craft.length, bought.glenn.length]).toEqual([0, 1]);
  });

  it('names each source and keeps variants, rewards, multiple sources and unknowns without duplicating rows', () => {
    for (const catalog of [furnitureCatalog, clothingCatalog]) {
      const all = Object.fromEntries(catalog.items.map(item => [item.id, { count: 1 }]));
      const sections = wishGroups(catalog, groupWishes(catalog, all));
      expect(sections.map(s => s.source)).toEqual(expect.arrayContaining(['glenn', '络米电视购', '星海唤舟', '星空街市', 'unknown']));
      expect(sections.map(s => s.source)).toContain('万象收藏奖励');
      if (catalog.id === 'clothing') {
        expect(sections.find(s => s.source === '季卡')?.rows).toHaveLength(8);
        expect(sections.find(s => s.source === '星空街市')?.rows).toHaveLength(16);
        expect(sections.find(s => s.source === 'other')!.rows.some(row => row.item.sources?.includes('挚友礼物'))).toBe(true);
      }
      expect(sections.flatMap(s => s.rows.map(row => row.id)).sort()).toEqual(Object.keys(all).sort());
      for (const source of ['络米电视购', '星海唤舟']) {
        expect(sections.find(s => s.source === source)!.rows.every(row => row.item.sources?.[0].startsWith(source))).toBe(true);
      }
    }
  });

  it('counts unpriced pieces separately and never treats a random box as a unit price', () => {
    const boxes = clothingCatalog.items.filter(item => item.sources?.includes('络米电视购盲盒'));
    expect(boxes).toHaveLength(29);
    const priced = clothingCatalog.items.find(item => item.sources?.[0] === '络米电视购' && item.price)!;
    const wishes = { [boxes[0].id]: { count: 3 }, [boxes[1].id]: { count: 2 }, [priced.id]: { count: 2 } };
    const groups = groupWishes(clothingCatalog, wishes);
    const tv = wishGroups(clothingCatalog, groups).find(group => group.source === '络米电视购')!;
    expect(tv.unpriced).toBe(5);
    expect(tv.subtotals).toEqual([{ currency: priced.currency, amount: priced.price! * 2 }]);
    const box = { ...boxes[0], price: 3000, currency: '络米足迹' };
    expect(wishPrices('other', [{ id: String(box.id), item: box, count: 3 }])).toEqual([]);
  });

  it('counts only current, readable finished pieces', () => {
    const row = { id: id(POST), count: 3 };
    expect(livingNeed(inventoryOf({ [row.id]: [4] }), row)).toEqual({ need: 0, exact: true });
    expect(livingNeed(inventoryOf({ [row.id]: [1] }), row)).toEqual({ need: 2, exact: true });
    for (const bag of [inventoryOf({ [row.id]: [{ old: 9 }] }), inventoryOf({ [row.id]: [null] }), null]) {
      expect(livingNeed(bag, row)).toEqual({ need: 3, exact: false });
    }
    const lower = inventoryOf({ [row.id]: [2] });
    lower.items[row.id].levels[0].sure = false;
    expect(livingNeed(lower, row)).toEqual({ need: 1, exact: false });
    expect(livingNeed(lower, { ...row, count: 2 })).toEqual({ need: 0, exact: true });
  });

  it('adds up what is bought elsewhere by currency', () => {
    const priced = (currency: string) => clothingCatalog.items.find((item) => item.currency === currency)!;
    const [footprints, stars] = [priced('络米足迹'), priced('小星线')];
    const groups = groupWishes(clothingCatalog, { [footprints.id]: { count: 2 }, [stars.id]: { count: 1 } });
    expect(wishPrices('other', groups.other)).toHaveLength(2);
    expect(wishPrices('other', groups.other)).toEqual(expect.arrayContaining([
      { currency: '络米足迹', amount: footprints.price! * 2 }, { currency: '小星线', amount: stars.price! },
    ]));
  });

  it('can keep furniture and clothing in one list, since they share no id', () => {
    expect([...clothingCatalog.ids].filter((itemId) => furnitureCatalog.ids.has(itemId))).toEqual([]);
  });
});

describe('saving the wishlist', () => {
  it('shows a change at once and writes quick changes in order to the account it was read from', async () => {
    await store().load();
    const first = store().change({ 1: { count: 1 } });
    const second = store().change({ 1: { count: 2 } });
    expect(store().record?.wishes).toEqual({ 1: { count: 2 } });
    await store().load(); // a reload in between must not bring the old list back
    await Promise.all([first, second]);
    expect(disk.writes).toEqual([['CN:1', { 1: { count: 1 } }], ['CN:1', { 1: { count: 2 } }]]);
    expect(store()).toMatchObject({ record: { wishes: { 1: { count: 2 } } }, unsaved: null });
  });

  it('goes back to what is saved when a write fails, and changes nothing before the list was read', async () => {
    await store().change({ 1: { count: 1 } });
    expect([store().record, disk.writes]).toEqual([null, []]);
    disk.wishes = { 1: { count: 4 } };
    await store().load();
    disk.fail = true;
    await store().change({ 1: null });
    await vi.waitFor(() => expect(store()).toMatchObject({ record: { wishes: { 1: { count: 4 } } }, unsaved: expect.any(String) }));
  });

  it('forgets the failure as soon as a later write is saved', async () => {
    await store().load();
    disk.fail = true;
    await store().change({ 1: { count: 1 } });
    await vi.waitFor(() => expect(store().unsaved).not.toBeNull());
    disk.fail = false;
    await store().change({ 1: { count: 2 } }); // no wishlist-changed event arrives here
    expect(store()).toMatchObject({ record: { wishes: { 1: { count: 2 } } }, unsaved: null });
  });
});

describe('the furniture and clothing pages', () => {
  let dom: ReturnType<typeof makeWorkbenchDom>;
  let root: Root;
  const onSearchAggregator = vi.fn();

  beforeEach(async () => {
    dom = makeWorkbenchDom();
    onSearchAggregator.mockClear();
    const memory = new Map<string, string>();
    vi.stubGlobal('localStorage', { getItem: (key: string) => memory.get(key) ?? null,
      setItem: (key: string, value: string) => memory.set(key, value), removeItem: (key: string) => memory.delete(key) });
    useCraftQueueStore.getState().clear();
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', dom.document.defaultView);
    vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
    vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
    const { createRoot } = await import('react-dom/client');
    root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
  });
  afterEach(async () => {
    await React.act(async () => root.unmount());
    vi.unstubAllGlobals();
  });

  const elements = () => dom.document.body.elements() as WorkbenchElement[];
  const at = (name: string, value?: string) =>
    elements().find((element) => element.getAttribute(name) !== null && (value === undefined || element.getAttribute(name) === value))!;
  const inside = (element: WorkbenchElement, name: string) =>
    element.elements('button').find((button) => button.getAttribute(name) !== null);
  const click = (element: WorkbenchElement) => React.act(async () => element.click());
  const show = (page: typeof FurnitureWorkbenchModal) =>
    React.act(async () => root.render(React.createElement(page, { open: true, variant: 'page', onClose: vi.fn(), onSearchAggregator })));

  it('wants a piece and looks for a seller right on the card', async () => {
    await show(FurnitureWorkbenchModal);
    const shopCard = () => elements().find((element) =>
      element.getAttribute('data-living-card') !== null && inside(element, 'data-shop-search'))!;
    const wanted = shopCard().getAttribute('data-living-card')!;
    await click(inside(shopCard(), 'data-shop-search')!);
    expect(onSearchAggregator).toHaveBeenCalledWith(furnitureCatalog.byId.get(wanted)!.name, 'shop');
    await click(inside(shopCard(), 'data-wish')!);
    expect(disk.wishes).toEqual({ [wanted]: { count: 1 } });
    expect(inside(shopCard(), 'data-wish')!.getAttribute('aria-pressed')).toBe('true');
    expect(at('data-tab', 'wishlist').textContent).toBe('handbook.living.wishTab(1)');
    await click(inside(shopCard(), 'data-wish')!);
    expect(disk.wishes).toEqual({});
  });

  it('does not call a wishlist empty that was not read, or could not be', async () => {
    // The backpack cannot be read either: this test has none
    const said = () => [/Wishlist[^:]*: (loading|cannot be read)/.exec(dom.document.body.textContent)?.[1], at('data-wish-empty') !== undefined];
    let refuse = (_why: Error) => {};
    disk.reading = new Promise((_, reject) => { refuse = reject; });
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    await vi.waitFor(() => expect(said()).toEqual(['loading', false]));
    await React.act(async () => refuse(new Error('坏了')));
    expect(said()).toEqual(['cannot be read', false]);
    await click(at('data-tab', 'browse'));
    expect(at('data-wish').getAttribute('disabled')).not.toBeNull();
    disk.reading = Promise.resolve();
    await React.act(async () => store().load());
    expect(at('data-wish').getAttribute('disabled')).toBeNull();
    await click(at('data-tab', 'wishlist'));
    expect(said()).toEqual([undefined, true]);
  });

  it('says that it could not be read, not that something was not saved, and goes on showing what it has', async () => {
    const text = () => dom.document.body.textContent;
    disk.wishes = { [id(BENCH)]: { count: 2 } };
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    disk.reading = Promise.reject(new Error('坏了'));
    await React.act(async () => store().load());
    const says = () => [/Wishlist[^:]*: cannot be read/, /Wishlist: could not be saved/].map((sentence) => sentence.test(text()));
    expect([...says(), at('data-wish-row', id(BENCH)) !== undefined]).toEqual([true, false, true]);
    disk.reading = Promise.resolve();
    disk.fail = true;
    await React.act(async () => { await store().change({ [id(BENCH)]: null }); });
    await vi.waitFor(() => expect(says()).toEqual([false, true]));
  });

  it('adds shop and craft items by pinyin and name, keeping the same search box and excluding existing wishes', async () => {
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    const input = at('data-wish-search');
    expect(at('data-wish-empty')).toBeDefined();
    await React.act(async () => input.input('gongyuanchangdeng'));
    await click(at('data-wish-result', id(BENCH)));
    expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 1 } });
    expect(at('data-wish-search')).toBe(input);
    expect(input.value).toBe('');
    await React.act(async () => input.input(BENCH));
    expect(at('data-wish-result', id(BENCH))).toBeUndefined();
    await React.act(async () => input.input(POST));
    await click(at('data-wish-result', id(POST)));
    expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 1 }, [id(POST)]: { count: 1 } });
  });

  it('adds clothing outside the shop and keeps the furniture wishes', async () => {
    const coat = clothingCatalog.items.find((item) => item.currency === '络米足迹')!;
    disk.wishes = { [id(BENCH)]: { count: 2 } };
    await show(ClothingWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    await React.act(async () => at('data-wish-search').input(coat.name));
    await click(at('data-wish-result', String(coat.id)));
    expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 2 }, [coat.id]: { count: 1 } });
  });

  it('separates costs by source even when two shops both take coins after a pinyin search', async () => {
    const shop = clothingCatalog.items.find(item => item.glenn !== undefined)!;
    const coins = clothingCatalog.items.find(item => item.currency === '碎钱')!;
    const boots = clothingCatalog.items.find(item => item.name === '新雨短靴')!;
    disk.wishes = { [id(BENCH)]: { count: 4 }, [shop.id]: { count: 2 }, [coins.id]: { count: 3 } };
    await show(ClothingWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    const input = at('data-wish-search');
    await React.act(async () => input.input('xinyuduanxue'));
    await click(at('data-wish-result', String(boots.id)));
    expect(input.value).toBe('');
    expect(at('data-wish-total')).toBeUndefined();
    const cost = () => at('data-wish-subtotal', '络米电视购').textContent;
    expect(cost()).toContain(boots.price + ' 络米足迹');
    expect(cost()).not.toContain('price=');
    expect(at('data-wish-section', '络米电视购')).toBeDefined();
    expect(at('data-wish-subtotal', 'glenn').textContent).toContain('price=' + shop.glenn! * 2);
    expect(at('data-wish-subtotal', '新春节碎钱小铺').textContent).toContain('price=' + coins.price! * 3);
    expect(at('data-wish-subtotal', 'glenn').textContent).not.toContain('络米足迹');
    const increase = at('data-wish-row', String(boots.id)).elements('button')
      .find(el => el.getAttribute('aria-label')?.startsWith('cropWorkbench.increaseCount'))!;
    await click(increase);
    expect(cost()).toContain(boots.price! * 2 + ' 络米足迹');
  });

  it('gives clothing a wishlist of its own, saved together with the furniture', async () => {
    const coat = clothingCatalog.items.find((item) => item.currency === '络米足迹')!;
    disk.wishes = { [id(BENCH)]: { count: 2 }, [coat.id]: { count: 1 } };
    await show(ClothingWorkbenchModal);
    expect(at('data-shop-search')).toBeDefined();
    expect(at('data-tab', 'wishlist').textContent).toBe('handbook.living.wishTab(1)');
    await click(at('data-tab', 'wishlist'));
    expect(at('data-wish-row', String(coat.id))).toBeDefined();
    expect(at('data-wish-row', id(BENCH))).toBeUndefined();
    expect(at('data-wish-subtotal', '络米电视购').textContent).toContain(`${coat.price} 络米足迹`);
    await click(at('data-tab', 'browse'));
    await click(at('data-wish', '0'));
    expect(Object.keys(disk.wishes)).toHaveLength(3);
    expect(disk.wishes[id(BENCH)]).toEqual({ count: 2 });
  });

  it('lists the wishes with their totals, and changes the way, the count and what is on it', async () => {
    disk.wishes = { [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 1 }, [id(BOTH)]: { count: 1 } };
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    expect(at('data-wish-subtotal', 'glenn').textContent).toContain('price=600');
    expect(at('data-wish-materials').textContent).toContain('碎木');
    const numbers = (section: string) => at('data-wish-section', section).elements('span')
      .filter(el => el.getAttribute('data-wish-index') !== null).map(el => el.textContent);
    expect(numbers('craft')).toEqual(['1', '2']);
    expect(numbers('glenn')).toEqual(['1']);
    expect((at('data-wish-section', 'craft').parentNode as WorkbenchElement).elements('ul')).toContain(at('data-wish-materials'));
    expect(at('data-wish-section', 'other')).toBeUndefined();
    await click(at('data-option', 'glenn'));
    expect(disk.wishes[id(BOTH)]).toEqual({ count: 1, way: 'glenn' });
    expect(numbers('craft')).toEqual(['1']);
    expect(numbers('glenn')).toEqual(['1', '2']);
    expect(at('data-wish-subtotal', 'glenn').textContent).toContain('price=' + (600 + byName(BOTH).glenn!));
    const row = () => at('data-wish-row', id(BOTH));
    const labelled = (text: string) => row().elements('button').find((button) => button.getAttribute('aria-label')?.startsWith(text))!;
    await click(labelled('cropWorkbench.increaseCount'));
    expect(disk.wishes[id(BOTH)]).toEqual({ count: 2, way: 'glenn' });
    expect(at('data-wish-subtotal', 'glenn').textContent).toContain('price=' + (600 + 2 * byName(BOTH).glenn!));
    await click(labelled('handbook.living.wishRemove'));
    expect(at('data-wish-subtotal', 'glenn').textContent).toContain('price=600');
    expect(row()).toBeUndefined();
    expect(Object.keys(disk.wishes).sort()).toEqual([id(BENCH), id(POST)].sort());
  });

  it('keeps the target after crafting, giving and undoing, and sizes materials and queue by the gap', async () => {
    const key = id(POST);
    disk.wishes = { [key]: { count: 5 } };
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    for (const [held, gap] of [[1, 4], [3, 2], [5, 0], [4, 1], [5, 0], [3, 2]]) {
      const record = readRecord({ inventory: afterScans({ furniture: { [key]: held } }) });
      await React.act(async () => useBackpack.setState({ record: { ...record, accountKey: 'CN:1' } }));
      expect(at('data-wish-need')?.getAttribute('data-wish-need')).toBe(gap ? String(gap) : undefined);
      expect(Boolean(at('data-wish-enough'))).toBe(!gap);
      expect(Boolean(at('data-wish-materials'))).toBe(Boolean(gap));
      if (gap) expect(at('data-wish-materials').textContent).toContain('×' + Object.values(byName(POST).craft!)[0] * gap);
      expect(disk.wishes[key]).toEqual({ count: 5 });
    }
    await click(at('data-craft-toggle'));
    expect(useCraftQueueStore.getState().entries).toEqual([{ id: key, count: 2 }]);
  });

  it('only imports DIY pieces, opens the queue and leaves the wishlist intact', async () => {
    const original = { [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 3 }, [id(BOTH)]: { count: 2, way: 'glenn' as const } };
    disk.wishes = structuredClone(original);
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    const record = readRecord({ inventory: afterScans({ furniture: { [id(POST)]: 3 } }) });
    await React.act(async () => useBackpack.setState({ record: { ...record, accountKey: 'CN:1' } }));
    expect(at('data-wish-enough')).toBeDefined();
    await React.act(async () => useBackpack.setState({ record: { ...record, accountKey: 'CN:2' } }));
    expect(at('data-wish-enough')).toBeUndefined();
    await click(at('data-craft-from-wishes'));
    expect(at('data-craft-pick', id(POST))).toBeDefined();
    expect(at('data-craft-pick', id(BOTH))).toBeUndefined();
    expect(at('data-craft-deduct')).toBeUndefined();
    await React.act(async () => at('data-craft-import-row', id(POST)).elements('input')[0].input('2'));
    await click(at('data-craft-merge'));
    expect(at('data-craft-queue')).toBeDefined();
    expect(useCraftQueueStore.getState().entries).toEqual([{ id: id(POST), count: 2 }]);
    await React.act(async () => useCraftQueueStore.getState().setCount(id(POST), 1));
    expect(disk.wishes).toEqual(original);
    expect(disk.writes).toHaveLength(0);
  });

  it('removes what is already collected in one go', async () => {
    marksHost.mark('furniture', [id(BENCH)]);
    disk.wishes = { [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 1 } };
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    await click(at('data-wish-remove-owned'));
    expect(disk.wishes).toEqual({ [id(POST)]: { count: 1 } });
    expect(at('data-wish-remove-owned')).toBeUndefined();

    // Undo puts it back as it was; a second click does nothing.
    const { action, duration } = toast.success.mock.lastCall![1];
    expect(duration).toBe(8000);
    await React.act(async () => action.onClick());
    expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 1 } });
    const writes = disk.writes.length;
    await React.act(async () => action.onClick());
    expect(disk.writes).toHaveLength(writes);
  });

  it('undoes for the account the wishes came from, and leaves what was added since', async () => {
    disk.wishes = { [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 1 } };
    await store().load();
    const undo = await removeWishes([id(BENCH), id(POST)]);
    await store().change({ [id(POST)]: { count: 9 } });
    undo!();
    await vi.waitFor(() => expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 9 } }));
    const later = await removeWishes([id(BENCH)]);
    useWishlistStore.setState(({ record }) => ({ record: record && { ...record, accountKey: 'CN:2' } }));
    later!();
    await vi.waitFor(() => expect(disk.writes.at(-1)).toEqual(['CN:1', { [id(BENCH)]: { count: 2 } }]));
  });

  it('undoes for another account by what that one has now, which this page does not show', async () => {
    disk.wishes = { [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 1 } };
    await store().load();
    const undo = await removeWishes([id(BENCH), id(POST)]);
    disk.wishes = { [id(POST)]: { count: 9 } }; // another page has it back already, and wants more
    const elsewhere = ({ record }: ReturnType<typeof store>) => ({ record: record && { ...record, accountKey: 'CN:2', wishes: {} } });
    useWishlistStore.setState(elsewhere);
    await undo!();
    expect(disk.wishes).toEqual({ [id(BENCH)]: { count: 2 }, [id(POST)]: { count: 9 } });
  });

  it('does not say that they are off the list when that was not saved', async () => {
    marksHost.mark('furniture', [id(BENCH)]);
    disk.wishes = { [id(BENCH)]: { count: 2 } };
    await show(FurnitureWorkbenchModal);
    await click(at('data-tab', 'wishlist'));
    disk.fail = true;
    toast.success.mockClear();
    await click(at('data-wish-remove-owned'));
    await vi.waitFor(() => expect(dom.document.body.textContent).toContain('Wishlist: could not be saved'));
    expect([toast.success.mock.calls, at('data-wish-row', id(BENCH)) !== undefined]).toEqual([[], true]);
  });
});
