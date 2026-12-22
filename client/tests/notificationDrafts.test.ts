import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { NotificationSection } from '@/components/settings/NotificationSection';
import type { ActionMenuItem } from '@/components/ui/ActionMenu';
import { useAppStore } from '@/stores/appStore';
import { defaultExternalNotificationSettings } from '@/types/config';
import { makeWorkbenchDom } from './stubs/workbenchDom';
import i18n from '@/i18n';

vi.mock('@/components/settings/notification/useNotificationHistory', () => ({
  useNotificationHistory: () => ({ status: 'legacy' }),
}));

// Expose menu actions without mounting the portal or measuring the viewport.
vi.mock('@/components/ui/ActionMenu', () => ({
  ActionMenu: ({ items }: { items: ActionMenuItem[] }) => items.map(item =>
    createElement('button', { key: item.id, disabled: item.disabled, onClick: item.onSelect }, item.id)),
}));

let root: Root;
let dom: ReturnType<typeof makeWorkbenchDom>;
const settings = () => useAppStore.getState().externalNotification;
const click = (label: string) => act(async () => {
  dom.document.body.elements('button').find(button => button.textContent === label)!.click();
});
const input = (value: string, index = 0) => act(async () => {
  dom.document.body.elements('input')[index].input(value);
});

beforeEach(async () => {
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', Object.assign(dom.document.defaultView, { setTimeout, clearTimeout }));
  const { createRoot } = await import('react-dom/client');
  useAppStore.setState({ externalNotification: defaultExternalNotificationSettings });
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
  await act(async () => root.render(createElement(NotificationSection)));
});

afterEach(async () => {
  await act(async () => root.unmount());
  vi.unstubAllGlobals();
});

it.each(['customWebhook', 'serverChanMax', 'telegram'])('discards empty %s editors without enabling delivery', async type => {
  await click(type);
  await input('   ');
  expect(settings().configs).toEqual([]);
  expect(settings().delivery.enable).toBe(false);
  await click(i18n.t('notification.collapse'));
  expect(dom.document.body.elements('article')).toHaveLength(0);
  await click(type);
  await click(i18n.t('common.delete'));
  expect(dom.document.body.elements('article')).toHaveLength(0);
  expect(settings().configs).toEqual([]);
});

it('saves Telegram once, keeps delivery off and pauses the channel when its topic changes', async () => {
  await click('telegram');
  const toggle = () => dom.document.body.elements('article')[0].elements('button')
    .find(button => button.getAttribute('role') === 'switch')!;
  expect(toggle().matches(':disabled')).toBe(true);
  await input('-1234', 1);
  expect(settings().configs).toMatchObject([{ type: 'telegram', enabled: false, chatId: '-1234' }]);
  expect(toggle().matches(':disabled')).toBe(true);
  await input('123456:synthetic-test-token-only');
  expect(settings().delivery.enable).toBe(false);
  await act(async () => toggle().click());
  expect(settings().configs[0].enabled).toBe(true);
  await input('17', 2);
  expect(settings().configs).toMatchObject([{ type: 'telegram', enabled: false, messageThreadId: '17' }]);
  expect(settings().delivery.enable).toBe(false);
  await click(i18n.t('notification.collapse'));
  expect(dom.document.body.elements('input')).toHaveLength(0);
});

it('saves a webhook once and keeps its editor open across subsequent edits', async () => {
  await click('customWebhook');
  await input('https://example.org');
  expect(settings().delivery.enable).toBe(true);
  await input('https://example.org/updated');
  expect(settings().configs).toMatchObject([{ type: 'customWebhook', url: 'https://example.org/updated' }]);
  await click(i18n.t('notification.collapse'));
  expect(dom.document.body.elements('article')).toHaveLength(1);
  expect(dom.document.body.elements('input')).toHaveLength(0);
});

it('keeps a disabled draft local and preserves its preference on save', async () => {
  await click('serverChanMax');
  const card = dom.document.body.elements('article')[0];
  const toggle = card.elements('button').find(button => button.getAttribute('role') === 'switch')!;
  await act(async () => toggle.click());
  expect(settings().configs).toEqual([]);
  await input('sample');
  expect(settings().configs).toMatchObject([{ type: 'serverChanMax', enabled: false }]);
  expect(settings().delivery.enable).toBe(false);
});

it('respects a master switch turned off while a draft is open', async () => {
  await click('serverChanMax');
  const setDelivery = useAppStore.getState().setExternalNotificationDelivery;
  await act(async () => setDelivery({ enable: true }));
  await act(async () => setDelivery({ enable: false }));
  await input('sample');
  expect(settings().configs).toMatchObject([{ type: 'serverChanMax', sendKey: 'sample' }]);
  expect(settings().delivery.enable).toBe(false);
});
