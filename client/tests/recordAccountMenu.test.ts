import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { makeWorkbenchDom } from './stubs/workbenchDom';
import { setLanguage } from '@/i18n';
import { RecordAccountMenu } from '@/components/shell/RecordAccountMenu';
import { taskEnded, useAccounts } from '@/records/account/shownAccount';

const { read, watch } = vi.hoisted(() => ({ read: vi.fn(), watch: new Map<string, () => void>() }));
vi.mock('@/utils/hostClient', async original => ({
  ...await original<object>(),
  apiGet: read,
  watchJournal: (name: string, listener: () => void) => { watch.set(name, listener); return () => watch.delete(name); },
}));
// Positioning is tested separately. Keep the real menu, picker and directory.
vi.mock('@/components/shell/SidebarPopover', () => ({ SidebarPopover: ({ children }: { children: React.ReactNode }) => children }));
const anna = 'CN:100000001';
const ben = 'CN:200000002';
const listing = (active = anna) => ({
  account_key: active,
  accounts: [anna, ben, 'default'].map(key => ({ key, uid: key === 'default' ? null : key.slice(3), is_active: key === active })),
});
let root: Root;
let dom: ReturnType<typeof makeWorkbenchDom>;
beforeEach(async () => {
  setLanguage('zh-CN');
  useAccounts.setState(useAccounts.getInitialState(), true);
  read.mockReset().mockResolvedValue(listing());
  dom = makeWorkbenchDom();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});
afterEach(async () => {
  await React.act(async () => root.unmount());
  expect(watch.size).toBe(0);
  vi.unstubAllGlobals();
  setLanguage('en-US');
});

const render = (collapsed: boolean) => React.act(async () => root.render(React.createElement(RecordAccountMenu, { collapsed })));
const buttons = () => dom.document.body.elements('button');
const toggle = () => React.act(async () => buttons()[0].click());
const choose = (label: string) => React.act(async () => buttons().slice(1).find(el => el.textContent.includes(label))!.click());
it.each([true, false])('lets the player pin, release and see unclaimed records, collapsed %s', async collapsed => {
  await render(collapsed);
  expect(read.mock.calls).toEqual([['/record-accounts']]);
  expect(buttons()[0].getAttribute('aria-label')).toContain('100***001');
  expect(buttons()[0].textContent).toBe(collapsed ? '' : '100***001');
  expect(buttons()[0].getAttribute('data-mp-tooltip')).toContain('UID 100***001');
  expect(buttons()[0].getAttribute('aria-haspopup')).toBe('dialog');
  await toggle();
  expect(buttons()[0].getAttribute('aria-expanded')).toBe('true');
  expect(dom.document.body.textContent).not.toContain('200000002');
  await choose('200***002');
  expect(dom.document.activeElement).toBe(buttons()[0]);
  expect(buttons()[0].getAttribute('aria-expanded')).toBe('false');
  expect(buttons()[0].textContent).toBe(collapsed ? '' : '200***002');
  expect(buttons()[0].getAttribute('aria-label')).toContain('手动选择');
  expect(useAccounts.getState()).toMatchObject({ shown: ben, picked: ben, pinned: true });
  await React.act(async () => { taskEnded({ account: anna, in_use: true }); watch.get('records-written')!(); });
  expect(buttons()[0].getAttribute('aria-label')).toContain('200***002');
  await toggle();
  await choose('默认记录');
  expect(useAccounts.getState().shown).toBe('default');
  expect(buttons()[0].textContent).toBe(collapsed ? '' : '默认记录');
  await toggle();
  await choose('跟随游戏账号');
  expect(useAccounts.getState()).toMatchObject({ shown: anna, picked: null });
  read.mockResolvedValue(listing(ben));
  await React.act(async () => { watch.get('records-written')!(); });
  expect(useAccounts.getState().shown).toBe(ben);
});

it('offers a retry and ignores late directory responses', async () => {
  read.mockRejectedValueOnce(new Error('offline'));
  await render(false);
  expect(useAccounts.getState().shown).toBeNull();
  expect(buttons()[0].getAttribute('aria-label')).toContain('重新读取');
  await toggle();
  let finish!: (data: ReturnType<typeof listing>) => void;
  read.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  await React.act(async () => { watch.get('account-record-changed')!(); });
  read.mockResolvedValue(listing(ben));
  await React.act(async () => { watch.get('records-written')!(); });
  await React.act(async () => { finish(listing()); });
  expect(useAccounts.getState().shown).toBe(ben);
});
