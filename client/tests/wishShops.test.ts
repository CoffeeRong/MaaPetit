import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Wish, WishChanges } from '@/records/wishlist/wishlist';
import { forget, readRecord, toldRecord } from './stubs/accountRecord';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), updateWishlist: vi.fn(), toast: { success: vi.fn(), error: vi.fn() }, visit: vi.fn(), tauri: false }));
vi.mock('@/services/starVisitService', async (original) => ({ ...await original<object>(), startOneClickStarVisit: mocks.visit }));
vi.mock('@/services/aggregatorService', async (original) => ({ ...await original<object>(), aggregatorFetch: mocks.fetch }));
/** What each account has given, as the neighbor records of the host have it, and who wants to hear of a change. */
const host = vi.hoisted(() => ({
  sent: {} as Record<string, NeighborRecord['sent']>, unreadable: false, answers: Promise.resolve(), changed: [] as (() => void)[],
}));
vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/accountRecord')).withRecords({
  watch: (event, refresh) => { if (event === 'account-record-changed') host.changed.push(refresh); },
  read: async (record, account) => {
    if (record !== 'neighbors') throw new Error('nobody was to ask for it');
    await host.answers;
    if (host.unreadable) throw new Error('友邻记录文件格式无效。');
    // As the host answers when it is asked for an account that it does not know (any more): with the record of another one, under its name
    const key = account === null || account in host.sent ? account ?? ME : Object.keys(host.sent)[0] ?? account;
    return toldRecord(key, { found: {}, settled: {}, sent: structuredClone(host.sent[key] ?? {}) });
  },
  change: (_record, account, changes: WishChanges) => mocks.updateWishlist(account, changes),
}, await original<object>()));
vi.mock('@/utils/paths', async (original) => ({ ...await original<object>(), isTauri: () => mocks.tauri }));
vi.mock('sonner', () => ({ toast: mocks.toast }));
vi.mock('react-i18next', async (original) => ({
  ...await original<object>(),
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params && Object.keys(params).length ? `${key}(${Object.entries(params).map(([k, v]) => `${k}=${String(v)}`).join(',')})` : key,
    i18n: { language: 'zh-CN', resolvedLanguage: 'zh-CN' },
  }),
}));
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));

import i18n from '@/i18n';
import { WishShops } from '@/features/furniture-clothing/WishShops';
import { aggregatorWindowKey } from '@/catalog/listing';
import { shopDay } from '@/services/shopOffersService';
import { findShops, markBought, skipShop, useWishShops } from '@/flows/wishShops';
import { purchasesLeft, setPurchasesLeft, usePurchases } from '@/records/purchases/purchasesStore';
import { useAppStore } from '@/stores/appStore';
import { useNeighborRecord, type NeighborRecord } from '@/records/neighbors/neighborRecordStore';
import { useWishlistStore } from '@/records/wishlist/wishlistStore';
import { clothingCatalog } from '@/catalog/clothingCatalog';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { planShopStops, type ShopOffers } from '@/records/purchases/shopStops';

const offers = (shops: Record<string, string>): ShopOffers => new Map(Object.entries(shops).map(([star, ids]) => [star, new Set(ids)]));
const wants = (counts: Record<string, number>) => new Map(Object.entries(counts));
const stars = (stops: { star: string }[]) => stops.map(({ star }) => star).sort();
const pieces = (stops: { items: { count: number }[] }[]) => stops.flatMap(({ items }) => items).reduce((sum, { count }) => sum + count, 0);

describe('choosing the shops', () => {
  const each = (ids: string) => wants(Object.fromEntries([...ids].map((id) => [id, 1])));

  it('finds the fewest shops for five pieces, where the fullest shop first would take one more', () => {
    const stops = planShopStops(each('abcde'), offers({ full: 'abcd', left: 'abe', right: 'cd', other: 'ce' }), 5);
    expect(stops).toHaveLength(2);
    expect(pieces(stops)).toBe(5);
    const better = planShopStops(each('abcdef'), offers({ full: 'abcd', x: 'abe', y: 'cdf' }), 6);
    expect(stars(better)).toEqual(['x', 'y']);
  });

  it('buys no more than the day allows, and one kind several times in one shop', () => {
    expect(planShopStops(wants({ a: 3, b: 4 }), offers({ one: 'a', both: 'ab' }), 5))
      .toEqual([{ star: 'both', items: [{ id: 'a', count: 3 }, { id: 'b', count: 2 }] }]);
    expect(planShopStops(wants({ a: 9 }), offers({ one: 'a' }), 2)).toEqual([{ star: 'one', items: [{ id: 'a', count: 2 }] }]);
    expect(planShopStops(each('ab'), offers({ one: 'ab' }), 0)).toEqual([]);
  });

  it('takes what there is when nobody sells the rest', () => {
    expect(planShopStops(each('abc'), offers({ one: 'a', two: 'z' }), 5)).toEqual([{ star: 'one', items: [{ id: 'a', count: 1 }] }]);
    expect(planShopStops(each('a'), offers({}), 5)).toEqual([]);
    expect(planShopStops(new Map(), offers({ one: 'a' }), 5)).toEqual([]);
  });

  it('names every piece once and leaves no shop without one, also with more shops than it tries out', () => {
    const ids = 'abcdefgh';
    const single = offers(Object.fromEntries([...ids].map((id) => [`shop-${id}`, id])));
    const stops = planShopStops(each(ids), single, 5);
    expect([stops.length, pieces(stops)]).toEqual([5, 5]);
    expect(stops.every(({ items }) => items.length === 1)).toBe(true);
    const overlap = planShopStops(each('abcd'), offers({ one: 'abc', two: 'bcd' }), 4).flatMap(({ items }) => items.map(({ id }) => id));
    expect([...overlap].sort()).toEqual([...'abcd']);
  });

  it('is quick with a long list and hundreds of shops', () => {
    const ids = Array.from({ length: 30 }, (_, index) => String(index));
    const shops: ShopOffers = new Map(Array.from({ length: 900 }, (_, shop) =>
      [`shop${shop}`, new Set([ids[shop % 30], ids[(shop * 7 + 3) % 30], ids[(shop * 11 + 5) % 30]].slice(0, 1 + (shop % 3)))]));
    const began = performance.now();
    expect(pieces(planShopStops(new Map(ids.map((id) => [id, 1])), shops, 5))).toBe(5);
    expect(performance.now() - began).toBeLessThan(500);
  });
});

const sold = (catalog: typeof furnitureCatalog, index: number) => catalog.items.filter((item) => item.glenn !== undefined && !item.craft)[index];
const [CHAIR, LAMP] = [sold(furnitureCatalog, 0), sold(furnitureCatalog, 1)];
const COAT = sold(clothingCatalog, 0);
const BOTH = furnitureCatalog.items.find((item) => item.glenn !== undefined && item.craft)!;
const [ONE, TWO, THREE] = ['AAAA1111', 'BBBB2222', 'CCCC3333'];
const listing = (name: string, star_code: string, more = {}) => ({ id: `${name}${star_code}`, item_name: name, star_code, status: 'active', ...more });
const answer = (items: object[], more = {}) => ({ data: { items }, stale: false, windowKey: aggregatorWindowKey('shop_items'), ...more });
const [ME, OTHER] = ['CN:100000001', 'CN:100000002'];
const wish = (wishes: Record<string, Wish>, accountKey = ME) => useWishlistStore.setState({ record: readRecord({ wishes }, { accountKey }) });
/** The neighbor record of whom the pages show, as it was read */
const neighbors = (sent: NeighborRecord['sent'], accountKey = ME) => {
  const record = readRecord({ found: {}, settled: {}, sent }, { accountKey });
  useNeighborRecord.setState({ record, told: record, error: null });
};
/** So many pieces bought for neighbors today */
const gifts = (count: number): NeighborRecord['sent'] => Object.fromEntries(Array.from({ length: count }, (_, n) => [`n${n}`, { day: shopDay(), gift: '1101', bought: true }]));
/** How many can still be bought */
const left = () => purchasesLeft(shopDay());
const search = () => useWishShops.getState().search!;

beforeEach(() => {
  vi.clearAllMocks();
  mocks.tauri = false;
  mocks.updateWishlist.mockImplementation(async (key: string, _changes: WishChanges) => ({ account_key: key, accounts: [], wishes: useWishlistStore.getState().record!.wishes }));
  Object.assign(host, { sent: {}, unreadable: false, answers: Promise.resolve() });
  useWishShops.setState({ progress: null, search: null, skipped: new Set() });
  usePurchases.setState(usePurchases.getInitialState(), true);
  useAppStore.setState({ gameServer: 'cn' });
  forget(useNeighborRecord);
  neighbors({});
  wish({ [CHAIR.id]: { count: 1 }, [LAMP.id]: { count: 2 }, [COAT.id]: { count: 1 } });
});
afterEach(() => vi.useRealTimers());

describe('looking for the shops', () => {
  it('searches furniture and clothing by name, once each, and keeps today\'s sellers only', async () => {
    mocks.fetch.mockImplementation(async ({ search: name }: { search: string }) => answer([
      listing(name, ONE.toLowerCase()), listing(name, 'not a code'), listing(name, TWO, { status: 'closed' }), listing(`${name}（大）`, THREE),
      listing(name, '', { star_code: undefined, starCode: THREE }),
    ]));
    await findShops();
    expect(mocks.fetch.mock.calls.map(([request]) => request)).toEqual([CHAIR, LAMP, COAT].map(({ name }) =>
      ({ endpoint: 'shop_items', search: name, page: 1, limit: 50 })));
    expect([...search().offers.keys()].sort()).toEqual([ONE, THREE]);
    expect([...search().offers.get(ONE)!].sort()).toEqual([CHAIR, LAMP, COAT].map(({ id }) => String(id)).sort());
    expect(useWishShops.getState().progress).toBeNull();
  });

  it('says what could not be checked, and stops asking after two failures in a row', async () => {
    mocks.fetch.mockResolvedValueOnce(answer([], { stale: true })).mockRejectedValue(new Error('offline'));
    await findShops();
    expect(mocks.fetch).toHaveBeenCalledTimes(2);
    expect(search().failed).toEqual([CHAIR, LAMP, COAT].map(({ id }) => String(id)));
  });

  it('takes no listing of yesterday', async () => {
    mocks.fetch.mockResolvedValue(answer([listing(CHAIR.name, ONE)], { windowKey: '2020-01-01' }));
    await findShops();
    expect(search().offers.size).toBe(0);
  });

  it('counts what was bought off the wishlist and off the day', () => {
    markBought([{ id: String(CHAIR.id), count: 1 }, { id: String(LAMP.id), count: 1 }]);
    expect(useWishlistStore.getState().record!.wishes).toEqual({ [LAMP.id]: { count: 1 }, [COAT.id]: { count: 1 } });
    expect(left()).toBe(3);
    // The next day there are five again.
    usePurchases.setState({ quota: { account: ME, day: '2020-01-01', left: 0 } });
    expect(left()).toBe(5);
    setPurchasesLeft(shopDay(), 9);
    expect(left()).toBe(5);
  });

  it('counts what was bought for a neighbor off the day as well', () => {
    neighbors({ ...gifts(2), own: { day: shopDay(), gift: '1101' }, before: { day: '2020-01-01', gift: '1101', bought: true } });
    expect(left()).toBe(3);
    markBought([{ id: String(CHAIR.id), count: 1 }]);
    expect(left()).toBe(2);
    // A number entered by hand counts from then on.
    setPurchasesLeft(shopDay(), 4);
    expect(left()).toBe(4);
    neighbors(gifts(3));
    expect(left()).toBe(3);
    neighbors({});
    expect(left()).toBe(5);
  });
});

describe('the list of shops', () => {
  let dom: ReturnType<typeof makeWorkbenchDom>;
  let root: Root;
  const elements = () => dom.document.body.elements() as WorkbenchElement[];
  const at = (attribute: string) => elements().find((element) => element.getAttribute(attribute) !== null);
  const shops = () => elements().map((element) => element.getAttribute('data-wish-shop')).filter(Boolean);
  const click = (attribute: string) => React.act(async () => at(attribute)!.click());

  beforeEach(async () => {
    dom = makeWorkbenchDom();
    vi.stubGlobal('React', React);
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', Object.assign(dom.document.defaultView as object, { setTimeout, clearTimeout }));
    vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
    vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
    const { createRoot } = await import('react-dom/client');
    root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
    mocks.fetch.mockImplementation(async ({ search: name }: { search: string }) => answer(
      name === COAT.name ? [listing(name, TWO), listing(name, THREE)] : [listing(name, ONE)]));
    await React.act(async () => root.render(React.createElement(WishShops)));
  });
  afterEach(async () => {
    await React.act(async () => root.unmount());
    vi.unstubAllGlobals();
  });

  describe('says how many pieces can still be bought', () => {
    const field = () => elements().find((element) => element.localName === 'input')!;
    const alert = () => elements().find((element) => element.getAttribute('role') === 'alert')?.textContent;
    const openAgain = () => React.act(async () => root.render(React.createElement(WishShops, { key: 'opened again' })));

    it('less those for the neighbors, also when nobody has opened their handbook', async () => {
      host.sent = { [ME]: gifts(2), [OTHER]: gifts(5) };
      forget(useNeighborRecord);
      await openAgain();
      expect(field().value).toBe('3');
      host.sent = { [ME]: gifts(1) }; // one of them was taken back, on this page or on another device
      await React.act(async () => { for (const refresh of host.changed) refresh(); });
      expect(field().value).toBe('4');
    });

    it('and not those of another account, when the host answers for that one', async () => {
      host.sent = { [ME]: gifts(1), [OTHER]: gifts(3) };
      forget(useNeighborRecord);
      await openAgain();
      expect(field().value).toBe('4');
      delete host.sent[ME];
      await React.act(async () => { for (const refresh of host.changed) refresh(); });
      expect([useWishlistStore.getState().record?.accountKey, field().value, alert()])
        .toEqual([ME, '5', i18n.t('records.unread', { record: i18n.t('records.names.neighbors') })]);
    });

    it('to the account the pages show: the number entered for one says nothing about the next', async () => {
      host.sent = { [ME]: gifts(1), [OTHER]: gifts(4) };
      forget(useNeighborRecord);
      await openAgain();
      expect(field().value).toBe('4');
      await React.act(async () => setPurchasesLeft(shopDay(), 0));
      expect(field().value).toBe('0');
      const { wishes } = useWishlistStore.getState().record!;
      await React.act(async () => { neighbors(gifts(4), OTHER); wish(wishes, OTHER); });
      expect(field().value).toBe('1');
      await React.act(async () => { neighbors(gifts(1)); wish(wishes); });
      expect(field().value).toBe('0');
    });

    it('and takes no number before it knows that, unless it cannot be read', async () => {
      const read = Promise.withResolvers<void>();
      Object.assign(host, { answers: read.promise, unreadable: true });
      forget(useNeighborRecord);
      await openAgain();
      expect([field().getAttribute('disabled') !== null, alert()]).toEqual([true, undefined]);
      await React.act(async () => read.resolve());
      expect([field().getAttribute('disabled') !== null, alert()])
        .toEqual([false, i18n.t('records.unread', { record: i18n.t('records.names.neighbors') })]);
    });
  });

  it('takes no number, and names none for certain, before it knows what was bought for the neighbors', async () => {
    const input = () => elements().find((element) => element.localName === 'input')!;
    useNeighborRecord.setState({ record: null, error: null, load: async () => {} });
    await React.act(async () => root.render(React.createElement(WishShops, { key: 'opened again' })));
    expect([input().getAttribute('disabled') !== null, at('data-record-line')]).toEqual([true, undefined]);
    await React.act(async () => useNeighborRecord.setState({ error: '坏了' }));
    expect(at('data-record-line')!.textContent).toMatch(/^Neighbor record: cannot be read/);
    expect(input().getAttribute('disabled')).toBeNull(); // the player knows, and can say
    await React.act(async () => useNeighborRecord.setState({ error: null, record: readRecord({ found: {}, settled: {}, sent: {} }) }));
    expect([input().getAttribute('disabled'), at('data-record-line')]).toEqual([null, undefined]);
    useNeighborRecord.setState({ load: useNeighborRecord.getInitialState().load });
  });

  it('reads what was bought for the neighbors when no page has yet, and takes that off too', async () => {
    const load = vi.fn(async () => neighbors({ heyu: { day: shopDay(), gift: '1101', bought: true } }));
    useNeighborRecord.setState({ record: null, load });
    await React.act(async () => root.render(React.createElement(WishShops, { key: 'opened again' })));
    expect(load).toHaveBeenCalledOnce();
    expect(elements().find((element) => element.localName === 'input')!.value).toBe('4');
    useNeighborRecord.setState({ load: useNeighborRecord.getInitialState().load });
  });

  it('asks nobody before the click, then lists the shops with what to buy there', async () => {
    expect(mocks.fetch).not.toHaveBeenCalled();
    await click('data-wish-shops-find');
    expect(shops()).toEqual([ONE, TWO]);
    expect(at('data-wish-shops-summary')!.textContent).toBe('handbook.living.shops.summary(pieces=4,shops=2)');
    expect(at('data-wish-shop')!.textContent).toContain(`${LAMP.name} ×2`);
  });

  it('has the visit button beside every star code, for the desktop client only', async () => {
    await click('data-wish-shops-find');
    const visits = () => elements().filter((element) => element.getAttribute('data-aggregator-visit-btn') !== null);
    expect(visits().map((element) => element.getAttribute('data-aggregator-visit-btn'))).toEqual([ONE, TWO]);
    expect(visits()[0].getAttribute('disabled')).not.toBeNull();
    expect(visits()[0].getAttribute('data-mp-tooltip')).toBe('aggregator.starVisit.unavailableDesktopOnly');
    mocks.tauri = true;
    await React.act(async () => useAppStore.setState({
      backendOS: 'windows', instances: [],
      projectInterface: { task: [{ name: 'star_visit' }], controller: [{ name: 'Win32', type: 'Win32' }], resource: [{ name: 'r' }] } as never,
    }));
    expect(visits()[0].getAttribute('disabled')).toBeNull();
    await click('data-aggregator-visit-btn');
    expect(mocks.visit).toHaveBeenCalledWith(ONE, undefined);
  });

  it('chooses again without a shop that was skipped, asking nobody', async () => {
    await click('data-wish-shops-find');
    const asked = mocks.fetch.mock.calls.length;
    await React.act(async () => skipShop(TWO));
    expect(shops()).toEqual([ONE, THREE]);
    await React.act(async () => { skipShop(ONE); skipShop(THREE); });
    expect(at('data-wish-shops-summary')!.textContent).toBe('handbook.living.shops.none');
    expect(mocks.fetch.mock.calls.length).toBe(asked);
  });

  it('drops a shop once everything there was bought', async () => {
    await click('data-wish-shops-find');
    await click('data-wish-shop-bought');
    expect(shops()).toEqual([TWO]);
    expect(useWishlistStore.getState().record!.wishes).toEqual({ [COAT.id]: { count: 1 } });
    await React.act(async () => setPurchasesLeft(shopDay(), 0));
    expect(at('data-wish-shops-summary')!.textContent).toBe('handbook.living.shops.usedUp');
  });

  it('shows nothing of another day', async () => {
    await click('data-wish-shops-find');
    await React.act(async () => useWishShops.setState({ search: { ...search(), day: '2020-01-01' } }));
    expect(shops()).toEqual([]);
    expect(at('data-wish-shops-expired')).toBeDefined();
  });

  it('no longer buys a piece that is to be crafted after all', async () => {
    wish({ [BOTH.id]: { count: 1, way: 'glenn' }, [COAT.id]: { count: 1 } });
    await click('data-wish-shops-find');
    expect(shops()).toEqual([ONE, TWO]);
    await React.act(async () => wish({ [BOTH.id]: { count: 1, way: 'craft' }, [COAT.id]: { count: 1 } }));
    expect(shops()).toEqual([TWO]);
    expect(at('data-wish-shops')!.textContent).not.toContain(BOTH.name);
  });

  it('puts the result away at every refresh, also the one after searching again', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-12-23T12:00:00+08:00') });
    vi.stubGlobal('window', Object.assign(dom.document.defaultView as object, { setTimeout, clearTimeout }));
    const nextDay = () => React.act(async () => vi.advanceTimersByTime(24 * 3_600_000));
    for (let day = 0; day < 2; day++) {
      await click('data-wish-shops-find');
      expect(shops()).toEqual([ONE, TWO]);
      expect(at('data-wish-shops-expired')).toBeUndefined();
      await nextDay();
      expect(shops()).toEqual([]);
      expect(at('data-wish-shops-expired')).toBeDefined();
    }
  });

  it('starts the day with all purchases again, without a search', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-12-23T12:00:00+08:00') });
    vi.stubGlobal('window', Object.assign(dom.document.defaultView as object, { setTimeout, clearTimeout }));
    const field = () => elements().find((element) => element.tagName.toLowerCase() === 'input') as unknown as HTMLInputElement;
    for (let day = 0; day < 2; day++) {
      await React.act(async () => setPurchasesLeft(shopDay(), 2));
      expect(field().value).toBe('2');
      await React.act(async () => vi.advanceTimersByTime(24 * 3_600_000));
      expect(field().value).toBe('5');
    }
    // Nothing was entered on this day, only bought for neighbors.
    await React.act(async () => neighbors(gifts(3)));
    expect(field().value).toBe('2');
    await React.act(async () => vi.advanceTimersByTime(24 * 3_600_000));
    expect(field().value).toBe('5');
  });

  it('is only there for the CN market', async () => {
    await React.act(async () => useAppStore.setState({ gameServer: 'asia' }));
    expect(at('data-wish-shops')).toBeUndefined();
  });
});
