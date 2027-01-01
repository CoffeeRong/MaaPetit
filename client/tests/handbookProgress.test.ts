import { createElement as h } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { HandbookProgress, ProgressGrid } from '@/components/items/HandbookProgress';
import { CollectIconHint } from '@/components/items/CollectIcon';
import { ProgressBar, progressState } from '@/components/ui/Progress';

describe('shared handbook progress', () => {
  it('does not round the first or the penultimate item to an endpoint', () => {
    expect(progressState(0, 1055).displayPercent).toBe(0);
    expect(progressState(1, 1055).displayPercent).toBe('<1');
    expect(progressState(1054, 1055)).toMatchObject({ complete: false, displayPercent: 99 });
    expect(progressState(1054, 1055).percent).toBeCloseTo(99.9052);
    expect(progressState(1055, 1055)).toMatchObject({ complete: true, displayPercent: 100 });
    expect(progressState(0, 0)).toMatchObject({ complete: false, known: false });
  });

  it('uses the same completion color in headers, groups and standalone bars', () => {
    const children = vi.fn(() => null);
    for (const current of [0, 1, 2]) {
      const marked = new Set([1, 2].slice(0, current));
      const header = renderToStaticMarkup(h(HandbookProgress<number>, { marked, total: 2, label: 'Count', children }));
      const grid = renderToStaticMarkup(h(ProgressGrid<number>, { marked, rows: [
        { id: 'some', label: 'Group', icon: h('i'), ids: [1, 2] },
        { id: 'empty', label: 'Empty', icon: h('i'), ids: [] },
      ] }));
      const album = renderToStaticMarkup(h(ProgressBar, { current, total: 2, className: 'mp-dex-prog-bar' }));
      expect(header).toContain('aria-haspopup="dialog"');
      expect(grid).not.toContain('Empty');
      expect(grid).toContain(`aria-valuenow="${current}"`);
      for (const markup of [header, grid, album]) {
        expect(markup.includes('mp-dex-prog-fill ok')).toBe(current === 2);
        expect(markup).toContain(`width:${current * 50}%`);
      }
    }
    expect(children).not.toHaveBeenCalled();
  });

  it('disables details for unknown marks or an unknown count without claiming zero', () => {
    for (const props of [{ marked: null, current: 0 }, { marked: new Set<string>(), current: null }]) {
      const summary = renderToStaticMarkup(h(HandbookProgress<string>, {
        ...props, total: 10, label: 'Count', children: () => null,
      }));
      expect(summary).toContain('Count ?/10');
      expect(summary).not.toContain('<button');
    }
  });

  it('keeps the summary without a toggle hint when no icons can be marked', () => {
    for (const props of [{ known: false, count: 2 }, { known: true, count: 0 }]) {
      expect(renderToStaticMarkup(h(CollectIconHint, props))).toBe('');
      const html = renderToStaticMarkup(h(CollectIconHint, props, 'Summary'));
      expect(html).toContain('Summary');
      expect(html).not.toContain('data-collect-icon-hint');
    }
  });
});
