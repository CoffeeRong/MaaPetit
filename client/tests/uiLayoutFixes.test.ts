import { readFileSync } from 'node:fs';
import * as React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { PageBanner, PageHeader } from '@/components/ui/PageFrame';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { HandbookLink } from '@/components/items/HandbookItem';
import { makeWorkbenchDom } from './stubs/workbenchDom';

vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8');

describe('HandbookLink long label wrapping', () => {
  let dom: ReturnType<typeof makeWorkbenchDom>;
  let root: Root;

  beforeEach(async () => {
    dom = makeWorkbenchDom();
    vi.stubGlobal('React', React);
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('document', dom.document);
    vi.stubGlobal('window', dom.document.defaultView);
    vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
    vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
    const container = dom.document.body.appendChild(dom.document.createElement('div'));
    const { createRoot } = await import('react-dom/client');
    root = createRoot(container as unknown as HTMLElement);
  });

  afterEach(async () => {
    await React.act(async () => root.unmount());
    vi.unstubAllGlobals();
  });

  it('wraps long localized gift names inside the button box instead of overflowing', async () => {
    await React.act(async () =>
      root.render(
        React.createElement(
          HandbookLink,
          { onClick: () => {} },
          'Mộc Nhân Rừng Đào Kiếm Hoàng ›',
        ),
      ),
    );
    dom.flushFrames();
    const button = dom.document.body.elements('button')[0];
    expect(button).toBeDefined();
    expect(button.className).toContain('mp-btn-wrap');
    expect(button.className).toContain('whitespace-normal');
    expect(button.className).toContain('h-auto');
    expect(button.className).toContain('max-w-full');
  });
});

describe('floating page-header window controls alignment', () => {
  it('reserves one compact row including a draggable grip and a maximized corner target', () => {
    const titleBar = read('../src/components/TitleBar.tsx');
    const css = read('../src/maapetit.css');

    expect(titleBar).not.toMatch(/mp-window-controls[^"]*\b(?:right-0|top-0)\b/);
    expect(titleBar).toContain('className="mp-window-grip" data-tauri-drag-region');
    expect(titleBar).toContain('data-maximized={isMaximized}');
    expect(css).toMatch(/\[data-window-platform='windows'\]\s*\{[^}]*--mp-header-height: 48px;[^}]*--mp-caption-button: 32px;[^}]*--mp-caption-grip: 24px;/);
    expect(css).toContain('--mp-caption-space: calc(3 * var(--mp-caption-button) + var(--mp-caption-grip) + 2 * var(--mp-caption-inset))');
    expect(css).toMatch(/\.mp-window-controls:not\(\.mp-startup-screen > \*\)\s*\{[^}]*top: var\(--mp-shell-pad\);[^}]*right: var\(--corner-offset\);/);
    expect(css).toContain("button[data-maximized='true']::after");
  });

  it('keeps the warning below the active header without changing caption padding', () => {
    expect(read('../src/components/shell/PageArea.tsx')).toContain('<PageBanner value={open ? banner : null}>');
    const header = React.createElement(PageHeader, { title: 'Tasks' });
    const warning = React.createElement('aside', null, 'Update');
    const markup = renderToStaticMarkup(React.createElement(PageBanner.Provider, { value: warning }, header));
    expect(markup).toBe(renderToStaticMarkup(header) + renderToStaticMarkup(warning));
    expect(read('../src/maapetit.css')).not.toMatch(/\.mp-shell-banners[^{}]*\.mp-page-header/);
  });
});
