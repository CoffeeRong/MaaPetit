import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import i18n from '@/i18n';
import { chestIsletIds } from '@/catalog/handbookStarsea';
import { flowerColorSummary } from '@/catalog/flowerHybrid';
import { EMPTY_SHOP_FACETS, EMPTY_SHOP_FILTERS } from '@/catalog/shopTags';
import { AggregatorShopFilterBar } from '@/features/aggregator/AggregatorShopFilterBar';
import { chestSummary } from '@/records/isletFilters';
import { cropSummary } from '@/records/marks';
import { preferenceSummary, unlockedPreferences } from '@/records/neighbors';

describe('summaries for the current handbook selection', () => {
  it('distinguishes base colors from every hybrid generation in the filtered list', () => {
    const colors = [0, 1, 2, 3].map(generation => ({ generation }));
    expect(flowerColorSummary(colors)).toEqual({ base: 1, hybrid: 3 });
    expect(flowerColorSummary(colors.slice(2))).toEqual({ base: 0, hybrid: 2 });
  });

  it('counts complete fruit sets separately from single day and multi-harvest crops', () => {
    const crops = [
      { crop: { singleDay: true, fruits: [1, 2] }, formsOwned: 1 },
      { crop: { singleDay: false, fruits: [3, 4] }, formsOwned: 2 },
    ];
    expect(cropSummary(crops)).toEqual({ daily: 1, multiple: 1, complete: 1 });
    expect(cropSummary(crops.slice(0, 1)).complete).toBe(0);
  });

  it('excludes islets without a chest, unvisited marks, and unread records', () => {
    const [first, second, third] = chestIsletIds;
    const rows = [first, second, third, 'no-chest'].map(id => ({ id }));
    const visits = new Set([first, second, 'no-chest']);
    expect(chestSummary(rows, visits, new Set([first]))).toEqual({ total: 3, opened: 1, unchecked: 1 });
    expect(chestSummary(rows.slice(3), visits, new Set())).toBeNull();
    expect(chestSummary(rows, visits, null)).toBeNull();
    expect(chestSummary(rows, null, new Set())).toBeNull();
  });

  it('ignores hidden neighbors and retained records of people marked unmet', () => {
    const record = { found: { heyu: { like: { '#浴缸': false, '#白色': true } } }, sent: {}, settled: {} };
    const rows = [{ id: 'heyu' }, { id: 'manna' }];
    expect(preferenceSummary(rows, new Set(['manna']), record)).toEqual({ met: 1, locked: 0, unknown: 9 });
    expect(preferenceSummary(rows.slice(0, 1), new Set(['heyu', 'manna']), record)).toEqual({ met: 1, locked: 1, unknown: 8 });
    const met = new Set(['heyu']);
    const unlocked = unlockedPreferences(met, record);
    expect([...unlocked]).toEqual(['heyu:like:#白色']);
    expect(unlockedPreferences(new Set(), record).size).toBe(0);
  });

  function shopBar(withChips: boolean, loading: boolean, truncated = false, expanded = true) {
    const noop = () => {};
    return renderToStaticMarkup(createElement(AggregatorShopFilterBar, {
      filters: EMPTY_SHOP_FILTERS, facets: EMPTY_SHOP_FACETS, loading, expanded,
      aggregated: true, isMobile: false, scannedCount: 8, upstreamTotal: truncated ? 12 : 8, matchedCount: 3,
      onToggleExpanded: noop, onToggleTag: noop, onClearGroup: noop, onRemoveChip: noop,
      extraChips: withChips ? [{ key: 'query', label: 'sample', remove: noop }] : [],
    }));
  }

  it.each([true, false])('shows one loading status with no facets, with chips: %s', withChips => {
    const html = shopBar(withChips, true);
    expect(html.match(/role="status"/g)).toHaveLength(1);
    const message = i18n.t('aggregator.itemFilter.scanning');
    expect(html.split(message)).toHaveLength(2);
    expect(html.includes('data-shop-active-chip="query"')).toBe(withChips);
    expect(html).not.toContain('data-testid="shop-filter-details"');
    expect(html.includes('data-testid="shop-filter-active-bar"')).toBe(withChips);
  });

  it.each([true, false])('keeps the loading message above the selected chips, expanded: %s', expanded => {
    const html = shopBar(true, true, true, expanded);
    const status = html.indexOf(i18n.t('aggregator.itemFilter.scanning'));
    expect(status).toBeGreaterThan(0);
    expect(status).toBeLessThan(html.indexOf('data-testid="shop-filter-active-bar"'));
    expect(html.match(/role="status"/g)).toHaveLength(1);
  });

  it.each([true, false])('shows the result summary after the chips once loaded, truncated: %s', truncated => {
    const html = shopBar(true, false, truncated);
    expect(html).not.toContain(i18n.t('aggregator.itemFilter.scanning'));
    const message = truncated
      ? i18n.t('aggregator.itemFilter.scopeHint', { scanned: 8, total: 12 })
      : i18n.t('aggregator.itemFilter.scopeExact', { matched: 3 });
    expect(html.indexOf(message)).toBeGreaterThan(html.indexOf('data-shop-active-chip="query"'));
  });
});
