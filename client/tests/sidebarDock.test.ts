import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { setLanguage } from '@/i18n';
import { useAppStore } from '@/stores/appStore';
import { DesktopSidebar } from '@/components/shell/DesktopSidebar';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

const shell = vi.hoisted(() => ({
  sidebarCollapsed: false,
  navigateRootPage: vi.fn(),
  toggleSidebarCollapsed: vi.fn(),
  toggleConnectPopover: vi.fn(),
  connectAnchorRef: { current: null },
  connectPopoverOpen: false,
}));
vi.mock('@/components/shell/ShellContext', () => ({ useShell: () => shell, useOptionalShell: () => shell }));
vi.mock('@/components/ui/Tooltip', () => ({ Tooltip: ({ children }: { children: React.ReactNode }) => children }));
vi.mock('@/components/ui/FloatingScroll', () => ({ FloatingScroll: () => null }));
vi.mock('@/components/ui/SelectionIndicator', () => ({ SelectionIndicator: () => null }));
vi.mock('@/components/shell/IntegrityNotice', () => ({ IntegrityBadge: () => null }));
vi.mock('@/components/TopBarUpdateIndicator', () => ({ TopBarUpdateIndicator: () => null }));
vi.mock('@/records/account/store', async original => ({
  ...await original<object>(),
  useRecordDirectory: () => ({ shown: 'CN:100000001', picked: null, refresh: vi.fn() }),
}));
vi.mock('@tauri-apps/api/core', async original => ({ ...await original<object>(), invoke: async () => false }));
vi.mock('@tauri-apps/api/event', async original => ({ ...await original<object>(), listen: async () => () => {} }));

let root: Root;
let dom: ReturnType<typeof makeWorkbenchDom>;
beforeEach(async () => {
  setLanguage('zh-CN');
  vi.clearAllMocks();
  dom = makeWorkbenchDom();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('navigator', { platform: 'Win32', userAgent: 'Windows NT 10.0' });
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});
afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
  setLanguage('en-US');
});

const render = (collapsed: boolean) => React.act(async () => {
  shell.sidebarCollapsed = collapsed;
  root.render(React.createElement(DesktopSidebar));
});
const click = (el: WorkbenchElement) => React.act(async () => el.click());
const row = (name: string) => dom.document.body.elements().find(el => el.className.split(' ').includes(name))!;

it.each(['windows', 'linux', 'web'] as const)('keeps each available control once and in order on the %s rail', async target => {
  const desktop = target !== 'web';
  if (desktop) Object.assign(dom.document.defaultView, { __TAURI__: {} });
  useAppStore.setState({
    backendOS: target === 'windows' ? 'windows' : 'linux', currentPage: 'settings', activeInstanceId: 'one',
    instanceConnectionStatus: { one: 'Connected' },
  });
  for (const collapsed of [false, true]) {
    await render(collapsed);
    const controls = row('mp-conn-context').elements('button');
    const tools = row('mp-conn-tools').elements('button');
    expect(controls).toHaveLength(2);
    expect(controls[0].getAttribute('aria-label')).toContain('已连接');
    expect(controls[0].elements('span').some(el => el.className.includes('mp-conn-dot-ok'))).toBe(true);
    expect(controls[1].textContent).toBe(collapsed ? '' : '100***001');
    expect(controls[1].getAttribute('aria-label')).toContain('记录账号');
    expect(tools).toHaveLength(target === 'windows' ? 5 : desktop ? 4 : 2);
    if (target === 'windows') expect(tools[0].getAttribute('data-testid')).toBe('sidebar-island-toggle');
    if (desktop) {
      expect(tools.at(-4)!.getAttribute('aria-label')).toContain('地图');
      expect(tools.at(-3)!.getAttribute('data-testid')).toBe('sidebar-window-pin');
    }
    const gear = tools.at(-2)!;
    const fold = tools.at(-1)!;
    expect(gear.getAttribute('aria-current')).toBe('page');
    expect(gear.getAttribute('aria-label')).toBe('设置');
    expect(gear.textContent).toBe('');
    expect(fold.getAttribute('aria-expanded')).toBe(String(!collapsed));
    expect(fold.getAttribute('aria-controls')).toBe('desktop-sidebar');
    expect([...controls, ...tools].every(el => el.getAttribute('aria-label'))).toBe(true);
    if (collapsed) expect([...controls, ...tools].every(el => el.className.includes('size-8'))).toBe(true);
    await click(controls[0]);
    expect(shell.toggleConnectPopover).toHaveBeenLastCalledWith(controls[0]);
    await click(gear);
    expect(shell.navigateRootPage).toHaveBeenLastCalledWith('settings');
    await click(fold);
    expect(shell.toggleSidebarCollapsed).toHaveBeenCalledTimes(collapsed ? 2 : 1);
  }
});
