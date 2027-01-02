import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AggregatorFetchRequest, AggregatorFetchResponse } from '@/services/aggregatorContract';
import type { AggregatorTarget } from '@/features/aggregator/channelState';
import { makeWorkbenchDom, WorkbenchEvent, type WorkbenchElement } from './stubs/workbenchDom';

const network = vi.hoisted(() => ({
  fetch: vi.fn(),
  clear: vi.fn(),
}));

vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }) }));
vi.mock('@/components/ui/Modal', () => ({
  ModalPortal: ({ children }: { children: React.ReactNode }) => children,
  useModalFocusTrap: vi.fn(),
}));
vi.mock('@/hooks/useIsMobile', () => ({
  useIsMobile: () => false,
  useMediaQuery: () => false,
}));
vi.mock('@/utils/weixinSession', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/utils/weixinSession')>();
  return {
    ...actual,
    useWeixinSession: () => ({ canReceiveAutomatically: false }),
  };
});
vi.mock('@/hooks/useStarVisitAvailability', () => ({
  useStarVisitAvailability: () => ({ available: false, reason: 'web' }),
}));
vi.mock('@/services/aggregatorService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/aggregatorService')>();
  return {
    ...actual,
    aggregatorFetch: network.fetch,
    aggregatorClearCache: network.clear,
    aggregatorWindowJitter: () => 3000,
    getAggregatorOwnerTokens: () => ({}),
  };
});

import i18n from '@/i18n';
import AggregatorPage from '@/features/aggregator/AggregatorPage';
import { gameItemName } from '@/catalog/itemNames';
import { fallbackChannelForSource, resolveInitialExactShopTarget } from '@/features/aggregator/channelState';
import { buildPublishRequests, validatePublishPayload } from '@/features/aggregator/publishRequests';
import { useAppStore } from '@/stores/appStore';
import { aggregatorWindowKey, type AggregatorListData } from '@/catalog/listing';

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;
let target: AggregatorTarget | null;

function makeListResponse(request: AggregatorFetchRequest): AggregatorFetchResponse<AggregatorListData> {
  return {
    endpoint: request.endpoint,
    cacheKey: `${request.source ?? 'cn'}:${request.endpoint}:${request.search ?? ''}`,
    source: 'network_fresh',
    stale: false,
    degradedReason: null,
    fetchedAt: Date.now(),
    expiresAt: Date.now() + 60_000,
    cooldownUntil: 0,
    etag: null,
    upstreamStatus: 200,
    windowKey: aggregatorWindowKey(request.endpoint, Date.now(), request.source),
    data: {
      grouped: request.endpoint === 'shop_items' && !request.source,
      items: [],
      pagination: { page: 1, limit: request.limit ?? 25, total: 0, totalPages: 1 },
    },
  };
}

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  vi.setSystemTime(Date.parse('2026-12-08T12:00:00+08:00'));
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  target = null;
  network.fetch.mockReset();
  network.fetch.mockImplementation(async (request: AggregatorFetchRequest) => makeListResponse(request));
  network.clear.mockReset();
  network.clear.mockResolvedValue({});
  useAppStore.setState({ gameServer: 'cn' });
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const renderPage = () => React.act(async () => root.render(React.createElement(AggregatorPage, { target })));
const elements = () => dom.document.body.elements() as WorkbenchElement[];
const searchInput = () => elements().find((element) => element.localName === 'input')!;

const submit = () => React.act(async () => {
  elements().find(el => el.getAttribute('role') === 'search')!.dispatchEvent(new WorkbenchEvent('submit'));
});

describe('aggregator channel and source transitions', () => {
  it('keeps an explicit server search on submit and returns to pinyin after editing the query', async ({ onTestFinished }) => {
    const language = i18n.language;
    onTestFinished(() => { void i18n.changeLanguage(language); });
    await i18n.changeLanguage('zh-CN');
    const fallback = () => elements().find(el => el.localName === 'button' && el.textContent === i18n.t('aggregator.searchTextFallback'));
    await renderPage();
    await React.act(async () => searchInput().input('xm'));
    await submit();
    expect(fallback()).toBeDefined();
    await React.act(async () => fallback()!.click());
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(network.fetch.mock.calls.at(-1)?.[0]).toMatchObject({ endpoint: 'shop_items', search: 'xm' });
    expect(fallback()).toBeUndefined();

    await submit();
    await submit();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(350); });
    expect(fallback()).toBeUndefined();
    expect(network.fetch.mock.calls.at(-1)?.[0].search).toBe('xm');

    await React.act(async () => searchInput().input('huanggua'));
    await submit();
    expect(fallback()).toBeDefined();
    await React.act(async () => searchInput().input(''));
    await submit();
    expect(searchInput().value).toBe('');
    expect(fallback()).toBeUndefined();
    await React.act(async () => searchInput().input('xm'));
    await submit();
    expect(fallback()).toBeDefined();
  });

  it('cancels a pending 350ms search debounce and clears search when switching market source', async () => {
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });
    network.fetch.mockClear();

    await React.act(async () => {
      searchInput().input('布艺小方凳');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(150); });
    expect(network.fetch).not.toHaveBeenCalled();

    // Switch market source mid-debounce (before 350ms elapses).
    await React.act(async () => {
      useAppStore.getState().setGameServer('asia');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(500); });

    expect(searchInput().value).toBe('');
    const gametaCalls = network.fetch.mock.calls.map(([req]) => req as AggregatorFetchRequest);
    expect(gametaCalls.some((req) => req.source === 'gameta_asia')).toBe(true);
    expect(gametaCalls.some((req) => Boolean(req.search))).toBe(false);
  });

  it('does not leak a previously committed search into the first CN request when switching from Asia via store', async () => {
    useAppStore.setState({ gameServer: 'asia' });
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    // Commit a first search on Asia.
    await React.act(async () => {
      searchInput().input('布艺小方凳');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(350); });
    expect(searchInput().value).toBe('布艺小方凳');

    // Type a second query and switch back to CN before the 350ms debounce fires.
    network.fetch.mockClear();
    await React.act(async () => {
      searchInput().input('灿烂月亮椅');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(150); });

    await React.act(async () => {
      useAppStore.getState().setGameServer('cn');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(500); });

    expect(searchInput().value).toBe('');
    const cnCalls = network.fetch.mock.calls
      .map(([req]) => req as AggregatorFetchRequest)
      .filter((req) => !req.source || req.source === 'cn');
    expect(cnCalls.length).toBeGreaterThan(0);
    expect(cnCalls[0].endpoint).toBe('shop_items');
    expect(cnCalls[0].search).toBeUndefined();
    expect(cnCalls.some((req) => Boolean(req.search))).toBe(false);
  });

  it('falls back unsupported featured_flower channel to shop_items on the very first request when switching from CN to Asia', async () => {
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    const flowerTab = elements().find((element) => element.getAttribute('id') === 'aggregator-tab-featured_flower')!;
    expect(flowerTab).toBeDefined();
    await React.act(async () => flowerTab.click());
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    await React.act(async () => {
      searchInput().input('雏菊');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(350); });
    network.fetch.mockClear();

    await React.act(async () => {
      useAppStore.getState().setGameServer('asia');
    });
    await React.act(async () => { await vi.advanceTimersByTimeAsync(500); });

    expect(searchInput().value).toBe('');
    const asiaCalls = network.fetch.mock.calls
      .map(([req]) => req as AggregatorFetchRequest)
      .filter((req) => req.source === 'gameta_asia');
    expect(asiaCalls.length).toBeGreaterThan(0);
    expect(asiaCalls[0].endpoint).toBe('shop_items');
    expect(asiaCalls[0].search).toBeUndefined();
    expect(asiaCalls.some((req) => req.endpoint === 'featured_flowers')).toBe(false);
    expect(asiaCalls.some((req) => Boolean(req.search))).toBe(false);
  });

  it('closes an open overlay dialog when a same-channel shop search jump arrives', async () => {
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    // Open publish overlay on the shop channel.
    const publishBtn = elements().find(
      (element) => element.tagName.toLowerCase() === 'button' && element.className.includes('aggregator-primary'),
    )!;
    await React.act(async () => publishBtn.click());
    expect(elements().some((element) => element.getAttribute('role') === 'dialog')).toBe(true);

    // Jump from another handbook with an exact shop search while already on the shop channel.
    target = { search: '布艺小方凳', channel: 'shop' };
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    expect(elements().some((element) => element.getAttribute('role') === 'dialog')).toBe(false);
    expect(searchInput().value).toBe(gameItemName('布艺小方凳', i18n.language));
    await submit();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(350); });
    expect(searchInput().value).toBe(gameItemName('布艺小方凳', i18n.language));
    const searched = network.fetch.mock.calls.map(([req]) => req as AggregatorFetchRequest);
    expect(searched.at(-1)).toMatchObject({ endpoint: 'shop_items', search: '布艺小方凳' });
  });

  it('does not pull the user back to shop when switching channels while the search it was opened with is still handed over', async () => {
    // The shell goes on handing over the same target until another page is opened.
    target = { search: '布艺小方凳', channel: 'shop' };
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });
    network.fetch.mockClear();

    const vegTab = elements().find((element) => element.getAttribute('id') === 'aggregator-tab-vegetable_price')!;
    expect(vegTab).toBeDefined();
    await React.act(async () => vegTab.click());
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    const calls = network.fetch.mock.calls.map(([req]) => req as AggregatorFetchRequest);
    expect(calls.some((req) => req.endpoint === 'vegetable_prices')).toBe(true);
    expect(calls.some((req) => req.endpoint === 'shop_items')).toBe(false);
  });

  it.each([true, false])('opens the shop when the source has no such channel as another page leads to (page open already: %s)', async (open) => {
    useAppStore.setState({ gameServer: 'asia' });
    if (open) await renderPage();
    target = { search: '雏菊', channel: 'featured_flower' };
    await renderPage();
    await React.act(async () => { await vi.advanceTimersByTimeAsync(0); });

    const endpoints = network.fetch.mock.calls.map(([req]) => (req as AggregatorFetchRequest).endpoint);
    expect(endpoints.length).toBeGreaterThan(0);
    expect(new Set(endpoints)).toEqual(new Set(['shop_items']));
  });
});

describe('aggregator channel helpers and publish request builder', () => {
  it('falls back unsupported channels to shop when switching to external sources', () => {
    expect(fallbackChannelForSource('cn', 'featured_flower')).toBe('featured_flower');
    expect(fallbackChannelForSource('gameta_asia', 'featured_flower')).toBe('shop');
    expect(fallbackChannelForSource('gameta_us', 'consignment')).toBe('consignment');
    expect(resolveInitialExactShopTarget('布艺小方凳', 'Fabric Stool')).toEqual({
      display: 'Fabric Stool',
      canonical: '布艺小方凳',
    });
    expect(resolveInitialExactShopTarget('', '')).toBeNull();
  });

  it('validates and builds offline publish requests for shop, vegetable_price, flower, consignment and wanted', () => {
    const base = {
      identity: { starCode: 'ab12cd34', authorName: 'Tester', authorUid: '123456789' },
      names: '布艺小方凳\n灿烂月亮椅',
      vegetables: [{ starCode: 'ab12cd34', authorName: 'Tester', gameUid: '123456789', cropName: '小麦', price: '20', note: '' }],
      flowers: [{ flower: '雏菊', starCode: 'ab12cd34' }],
      consignments: [{ itemName: '蓝莓', itemCount: '3' }],
      itemName: '草莓',
      itemCount: '2',
      post: 'https://www.miyoushe.com/example',
    };

    const shopCheck = validatePublishPayload('shop', base);
    expect(shopCheck.error).toBeNull();
    expect(shopCheck.shopItemNames).toEqual(['布艺小方凳', '灿烂月亮椅']);
    expect(buildPublishRequests('shop', base, shopCheck.shopItemNames, 'tok-1')).toEqual([{
      action: 'create_shop_items_batch',
      data: { ...base.identity, itemNames: ['布艺小方凳', '灿烂月亮椅'], authorClientToken: 'tok-1' },
    }]);

    expect(validatePublishPayload('vegetable_price', base).error).toBeNull();
    const vegReqs = buildPublishRequests('vegetable_price', base, [], 'tok-1');
    expect(vegReqs).toHaveLength(1);
    expect(vegReqs[0].action).toBe('create_vegetable_price');
    expect(vegReqs[0].data.starCode).toBe('AB12CD34');

    expect(validatePublishPayload('featured_flower', base).error).toBeNull();
    expect(buildPublishRequests('featured_flower', base, [], 'tok-1')).toEqual([{
      action: 'create_featured_flowers',
      data: { items: [{ flower: '雏菊', starCode: 'AB12CD34' }] },
    }]);

    expect(validatePublishPayload('consignment', base).error).toBeNull();
    expect(buildPublishRequests('consignment', base, [], 'tok-1')).toEqual([{
      action: 'create_consignment_items_batch',
      data: {
        items: [{ ...base.identity, itemName: '蓝莓', itemCount: 3 }],
        authorClientToken: 'tok-1',
      },
    }]);

    expect(validatePublishPayload('wanted', base).error).toBeNull();
    expect(buildPublishRequests('wanted', base, [], 'tok-1')).toEqual([{
      action: 'create_wanted_item',
      data: {
        ...base.identity,
        itemName: '草莓',
        itemCount: 2,
        miyoushePost: 'https://www.miyoushe.com/example',
        clientToken: 'tok-1',
        authorClientToken: 'tok-1',
      },
    }]);
  });
});
