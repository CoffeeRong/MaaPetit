import * as React from 'react';
import type { Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n, { setLanguage } from '@/i18n';
import type { NeighborChanges, NeighborsFound } from '@/records/neighbors/neighborRecordStore';
import { neighborById } from '@/catalog/handbookNeighbors';
import { loadLivingEntries } from '@/catalog/livingLookup';
import { foundCount } from '@/records/neighbors/neighborProgress';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

type Found = Record<string, Record<string, Record<string, boolean>>>;
const ACCOUNT = 'CN:100000001';
const OTHER = 'CN:100000002';
/** The records of the host by account, the account of the game, and what tells the page of a change. */
const host = vi.hoisted(() => ({
  records: {} as Record<string, Found>, account: 'CN:100000001', broken: false, unreadable: '', watching: [] as (() => void)[], asked: vi.fn(),
}));
const changed = () => host.watching.forEach((refresh) => refresh());
const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), dismiss: vi.fn() }));
vi.mock('sonner', () => ({ toast }));
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/components/ui/SelectDropdown', async (original) => ({
  ...await original<object>(),
  SelectDropdown: ({ value, options, onChange }: { value: string; options: { value: string; label: string }[]; onChange: (value: string) => void }) =>
    React.createElement('div', { 'data-selected': value }, options.map((option) =>
      // As the real one: the option that is selected already changes nothing
      React.createElement('button', { key: option.value, type: 'button', 'data-option': option.value, onClick: () => { if (option.value !== value) onChange(option.value); } }, option.label))),
}));
vi.mock('@/utils/hostClient', async (original) => {
  const real = await original<typeof import('@/utils/hostClient')>();
  const { withMarks } = await import('./stubs/marksHost');
  const { askedRecord } = await import('./stubs/accountRecord');
  const view = (key: string) => ({
    account_key: key,
    accounts: Object.keys(host.records).map((account) => ({ key: account, uid: account.slice(3), is_active: account === host.account })),
    found: structuredClone(host.records[key] ?? {}),
    settled: {},
    sent: {},
  });
  return withMarks({
    ...real,
    apiGet: async (path: string) => {
      const { record, accountKey } = askedRecord(path);
      if (record !== 'neighbors') return real.apiGet(path);
      host.asked(path);
      if (host.unreadable) throw new Error(host.unreadable);
      return view(accountKey ?? host.account);
    },
    apiPost: async (path: string, body: { record?: string; accountKey: string; changes: NeighborChanges }) => {
      if (body.record !== 'neighbors') return real.apiPost(path, body);
      if (host.broken || host.unreadable) throw new Error('refused');
      const found = (host.records[body.accountKey] ??= {});
      const some = <T>(entries: Record<string, T>, keep: (value: T) => boolean) => Object.fromEntries(Object.entries(entries).filter(([, value]) => keep(value)));
      const nonEmpty = (value: object) => Object.keys(value).length > 0;
      for (const [id, kinds] of Object.entries(body.changes.found ?? {})) {
        for (const [kind, names] of Object.entries(kinds)) {
          (found[id] ??= {})[kind] = some<boolean | null>({ ...found[id][kind], ...names }, (value) => value !== null) as Record<string, boolean>;
        }
        found[id] = some(found[id], nonEmpty);
      }
      host.records[body.accountKey] = some<Found[string]>(found, nonEmpty);
      return view(body.accountKey);
    },
    watchJournal: (event: string, refresh: () => void) => {
      if (event === 'account-record-changed') host.watching.push(refresh);
      return () => {};
    },
  });
});

import { NeighborWorkbenchModal } from '@/features/neighbors/NeighborWorkbenchModal';
import { AccountPicker } from '@/components/ui/AccountPicker';
import { showAccount } from '@/records/account/shownAccount';
import { useNeighborRecord } from '@/records/neighbors/neighborRecordStore';

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;

beforeEach(async () => {
  setLanguage('zh-CN');
  Object.assign(host, { records: {}, account: ACCOUNT, broken: false, unreadable: '' });
  useNeighborRecord.setState(useNeighborRecord.getInitialState(), true);
  freshMarks();
  Object.assign(marksHost, { active: ACCOUNT, accounts: [ACCOUNT, OTHER] });
  dom = makeWorkbenchDom();
  const store = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => { store.set(key, value); },
    removeItem: (key: string) => { store.delete(key); },
  });
  vi.stubGlobal('React', React);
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
const marked = (name: string, value?: string) =>
  elements().find((element) => (value === undefined ? element.getAttribute(name) !== null : element.getAttribute(name) === value));
const click = (element: WorkbenchElement) => React.act(async () => element.click());
const toggle = (gift: string) => (marked('data-named-gift', gift) ?? marked('data-gift-tag-card', gift))!.elements('button')
  .find((element) => element.getAttribute('data-gift-state') !== null) as WorkbenchElement;
const state = (gift: string) => toggle(gift).getAttribute('data-gift-state');
/** What a button says now; its text has the words of every state, so that it keeps its width. */
const says = (button: WorkbenchElement) => button.getAttribute('aria-label')!.split(' · ')[0];

async function show(neighbor: string | null, found: NeighborsFound = {}, others: Record<string, NeighborsFound> = {}) {
  host.records = structuredClone({ [ACCOUNT]: found, ...others }) as typeof host.records;
  await open(neighbor);
}

async function open(neighbor: string | null, variant: 'modal' | 'page' = 'modal') {
  await React.act(async () => root.render(React.createElement(NeighborWorkbenchModal, {
    open: true, onClose: vi.fn(), initialNeighborId: neighbor, variant,
  })));
  await React.act(async () => { await loadLivingEntries(); });
}

describe('what the player has found out about a neighbor', () => {
  it('says nothing about a neighbor without a record', async () => {
    await show('heyu');
    expect(marked('data-gifts-found')).toBeUndefined();
    expect([state('地三鲜'), state('浴缸')]).toEqual(['unknown', 'unknown']);
    expect(foundCount(neighborById.get('heyu')!, undefined)).toBeNull();
  });

  it('says of everything whether it is found out, and counts what is', async () => {
    await show('heyu', { heyu: { love: { 2289: true, 2010075: false }, like: { '#白色': true, '#浴缸': false }, dislike: { '#荤菜': true } } });
    expect(marked('data-gifts-found')!.textContent).toBe('喜好 3/10');
    // What the record does not mention is not known, which is not the same as not found out.
    expect(['得闲茶炉', '地三鲜', '白色', '浴缸', '水景'].map(state)).toEqual(['found', 'locked', 'found', 'locked', 'unknown']);
    expect([toggle('浴缸'), toggle('水景')].map(says)).toEqual(['未解锁', '未记录']);
  });

  it('is changed beside the thing or tag, and in the list of a tag', async () => {
    await show('heyu', { heyu: { love: { 2289: true } } });
    await click(toggle('地三鲜'));
    await click(toggle('水景'));
    expect(marked('data-gift-tag-peek')).toBeUndefined(); // the button does not open the list
    await click(marked('data-gift-tag', '浴缸')!);
    const button = () => marked('data-gift-tag-found')!;
    expect(button().getAttribute('aria-pressed')).toBe('false');
    await click(button());
    expect(button().getAttribute('aria-pressed')).toBe('true');
    expect(host.records[ACCOUNT].heyu).toEqual({ love: { 2289: true, 2010075: true }, like: { '#水景': true, '#浴缸': true } });
    await click(toggle('地三鲜'));
    expect(host.records[ACCOUNT].heyu.love[2010075]).toBe(false);
  });

  it('can be taken back after a slip, beside the tag and in its list', async () => {
    await show('heyu');
    const steps = async (button: () => WorkbenchElement) => {
      const seen: string[] = [];
      for (let step = 0; step < 3; step++) {
        await click(button());
        seen.push(says(button()));
      }
      return seen;
    };
    expect(await steps(() => toggle('浴缸'))).toEqual(['已解锁', '未解锁', '未记录']);
    // Nothing is left of it: no count of 0/10, and nobody was met.
    expect(host.records[ACCOUNT]).toEqual({});
    expect(marked('data-gifts-found')).toBeUndefined();
    await click(marked('data-gift-tag', '浴缸')!);
    expect(await steps(() => marked('data-gift-tag-found')!)).toEqual(['已解锁', '未解锁', '未记录']);
    expect(host.records[ACCOUNT]).toEqual({});
  });

  it('is written on the cards of the neighbors that have a record', async () => {
    await show(null, { heyu: { like: { '#白色': true } } });
    expect(marked('data-neighbor-found', 'heyu')!.textContent).toBe('喜好 1/10');
    expect(marked('data-neighbor-found', 'tika')).toBeUndefined();
  });
});

describe('who has been met', () => {
  const button = (label: string) => elements().find((element) => element.localName === 'button' && element.textContent === label);
  const met = (account = ACCOUNT) => marksHost.marked('neighbor', account);
  const icon = (id: string) => marked('data-neighbor-card', id)!.elements('button').find((element) => element.getAttribute('data-collect-icon') !== null);
  const found = { heyu: { like: { '#白色': true } }, tika: { like: { '#绿色': false } } };

  it('is told by what the account has found out, without a mark', async () => {
    await show(null, found, { [OTHER]: {} });
    expect(button('已结识 1')).toBeDefined();
    expect(met()).toEqual([]);
    await click(marked('data-option', OTHER)!);
    expect(button('已结识 0')).toBeDefined();
  });

  it('narrows the list to them, or to the others', async () => {
    await show(null, found);
    const cards = () => elements().map((element) => element.getAttribute('data-neighbor-card')).filter((id) => id !== null);
    await click(button('已结识 1')!);
    expect(cards()).toEqual(['heyu']);
    await click(button('未结识 9')!);
    expect(cards()).toHaveLength(9);
    expect(cards()).not.toContain('heyu');
  });

  it('can be corrected in the handbook and the detail without losing a discovery', async () => {
    await show(null, found);
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe('true');
    await click(icon('tika')!);
    expect(met()).toEqual(['tika']);
    expect(button('已结识 2')).toBeDefined();
    await click(marked('data-testid', 'handbook-batch-mark-btn')!);
    expect(met()).toHaveLength(9);
    expect(met()).not.toContain('heyu');
    await click(icon('heyu')!);
    expect(button('已结识 9')).toBeDefined();
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe('false');
    await click(button('未结识 1')!);
    expect(marked('data-neighbor-card', 'heyu')).toBeDefined();
    await click(marked('data-testid', 'handbook-batch-mark-btn')!);
    expect(met()).toHaveLength(10);
    await React.act(async () => root.render(null));
    await open('heyu');
    await click(button('已结识')!);
    expect(button('标记已结识')?.getAttribute('aria-pressed')).toBe('false');
    expect(state('白色')).toBe('found');
    expect(host.records[ACCOUNT]).toEqual(found);
  });

  it('is marked for the account whose record the page shows', async () => {
    await show(null, {}, { [OTHER]: {} });
    await click(marked('data-option', OTHER)!);
    await click(icon('tika')!);
    expect([met(), met(OTHER)]).toEqual([[], ['tika']]);
  });

  it('toggles a portrait in the list and opens details only with the name', async () => {
    await show(null, found);
    await click(marked('aria-label', i18n.t('handbook.list'))!);
    const row = () => marked('data-neighbor-list-row', 'heyu')!;
    const portrait = () => row().elements('button').find((item) => item.getAttribute('data-collect-icon') !== null)!;
    await click(portrait());
    expect(portrait().getAttribute('aria-pressed')).toBe('false');
    expect(toast.mock.lastCall![0]).toBe(i18n.t('handbook.metChangedItem', { name: '鹤玉' }));
    await click(button('鹤玉')!);
    expect(button('标记已结识')?.getAttribute('aria-pressed')).toBe('false');
    expect(state('白色')).toBe('found');
  });

  it.each(['unknown', 'inferred', 'manual yes', 'manual no'])('undo restores both sets on the original account (%s)', async (source) => {
    const manual = source === 'manual yes' ? 'neighbor' : source === 'manual no' ? 'neighbor-unmet' : null;
    if (manual) marksHost.mark(manual, ['heyu']);
    marksHost.mark('neighbor', ['tika'], { account: OTHER });
    const inferred = source === 'inferred' || source === 'manual no';
    await show(null, inferred ? found : {}, { [OTHER]: {} });
    const first = source === 'manual yes' || source === 'inferred';
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe(String(first));
    await click(icon('heyu')!);
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe(String(!first));
    const undo = toast.mock.lastCall![1].action.onClick;
    await click(marked('data-option', OTHER)!);
    marksHost.also('neighbor', ['yunguo'], { account: ACCOUNT });
    await React.act(async () => undo());
    expect(marksHost.asked.map(({ account }) => account)).toEqual([ACCOUNT, ACCOUNT]);
    expect(met(OTHER)).toEqual(['tika']);
    expect(marksHost.marked('neighbor-unmet', OTHER)).toEqual([]);
    expect(met().sort()).toEqual(manual === 'neighbor' ? ['heyu', 'yunguo'] : ['yunguo']);
    expect(marksHost.marked('neighbor-unmet')).toEqual(manual === 'neighbor-unmet' ? ['heyu'] : []);
    host.records[ACCOUNT] = inferred ? {} : found;
    await click(marked('data-option', ACCOUNT)!);
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe(String(manual ? first : !inferred));
  });

  it.each(['add', 'remove'])('undo restores independent overrides after a mixed batch (%s)', async (action) => {
    const clearing = action === 'remove';
    marksHost.mark('neighbor', ['tika']);
    marksHost.mark('neighbor-unmet', ['harpeno']);
    await show(null, found, { [OTHER]: {} });
    if (clearing) await click(button('已结识 2')!);
    await click(marked('data-testid', 'handbook-batch-mark-btn')!);
    if (clearing) {
      expect(dom.document.body.textContent).toContain(i18n.t('handbook.unmarkMetMessage', { count: 2 }));
      await click(button(i18n.t('handbook.batchClearConfirmAction', { count: 2 }))!);
    }
    expect(met()).toHaveLength(clearing ? 0 : neighborById.size - 1);
    const undo = toast.success.mock.lastCall![1].action.onClick;
    await click(marked('data-option', OTHER)!);
    await React.act(async () => undo());
    expect(marksHost.asked.map(({ account }) => account)).toEqual([ACCOUNT, ACCOUNT]);
    expect(met()).toEqual(['tika']);
    expect(marksHost.marked('neighbor-unmet')).toEqual(['harpeno']);
    expect(met(OTHER)).toEqual([]);
    expect(marksHost.marked('neighbor-unmet', OTHER)).toEqual([]);
  });

  it('keeps the saved correction if the host refuses to undo it', async () => {
    await show(null, found);
    await click(icon('heyu')!);
    marksHost.unwritable = 'disk full';
    await React.act(async () => toast.mock.lastCall![1].action.onClick());
    expect(marksHost.marked('neighbor-unmet')).toEqual(['heyu']);
    expect(icon('heyu')?.getAttribute('aria-pressed')).toBe('false');
  });

  it('is taken back with the last discovery, when that was a slip', async () => {
    await show('heyu', { heyu: { like: { '#白色': true } } });
    await click(toggle('白色'));
    await React.act(async () => root.render(null));
    await open(null);
    expect(button('已结识 0')).toBeDefined();
  });
});

describe('a record that cannot be read or saved', () => {
  const alerts = () => elements().filter((element) => element.getAttribute('role') === 'alert').map((element) => element.textContent);
  const states = () => elements().map((element) => element.getAttribute('data-gift-state')).filter((value) => value !== null);
  const unread = '友邻记录现在读不出来，重新打开这一页试试。';

  it.each([['heyu', 'modal'], [null, 'modal'], ['heyu', 'page']] as const)('is not shown as one with nothing in it (%s, %s)', async (neighbor, variant) => {
    host.records = { [ACCOUNT]: { heyu: { love: { 2289: true } } } };
    host.unreadable = '友邻记录文件格式无效。';
    await open(neighbor, variant);
    // On the desktop page the neighbor is a dialog in front of the list: it has to say so as well.
    expect(alerts()).toEqual(Array(variant === 'page' ? 2 : 1).fill(unread));
    expect(states()).toEqual([]);
    host.unreadable = '';
    await React.act(async () => changed());
    expect(alerts()).toEqual([]);
    if (neighbor) expect(state('得闲茶炉')).toBe('found');
  });

  it('has no buttons that do nothing until it was read', async () => {
    host.records = { [ACCOUNT]: {} };
    const read = Promise.withResolvers<void>();
    const { load } = useNeighborRecord.getState();
    useNeighborRecord.setState({ load: async () => { await read.promise; await load(); } });
    await open('heyu');
    expect(states()).toEqual([]);
    await click(marked('data-gift-tag', '浴缸')!);
    expect(marked('data-gift-tag-found')).toBeUndefined();
    await React.act(async () => read.resolve());
    expect(state('地三鲜')).toBe('unknown');
    expect(marked('data-gift-tag-found')).toBeDefined();
  });

  it('goes on showing what was read before, beside the reason, and saves no change', async () => {
    await show('heyu', { heyu: { love: { 2289: true } } });
    host.unreadable = '友邻记录文件格式无效。';
    await React.act(async () => changed());
    expect([alerts(), state('得闲茶炉'), marked('data-gifts-found')!.textContent]).toEqual([[unread], 'found', '喜好 1/10']);
    await React.act(async () => expect(await useNeighborRecord.getState().change({ found: { heyu: { love: { 2010075: true } } } })).toBe(false));
    expect(host.records).toEqual({ [ACCOUNT]: { heyu: { love: { 2289: true } } } });
  });

  it('leaves nothing of the account before on the page, and the way back to it', async () => {
    const [mine, theirs] = [{ heyu: { love: { 2289: true } } }, { heyu: { like: { '#白色': true } } }];
    await show('heyu', mine, { [OTHER]: theirs });
    host.unreadable = '友邻记录文件格式无效。';
    await click(marked('data-option', OTHER)!);
    expect([alerts(), states(), marked('data-gifts-found')]).toEqual([[unread], [], undefined]);
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(OTHER);
    expect(await useNeighborRecord.getState().change({ found: { heyu: { love: { 2010075: true } } } })).toBe(false);
    expect(host.records).toEqual({ [ACCOUNT]: mine, [OTHER]: theirs });
    host.unreadable = '';
    await click(marked('data-option', ACCOUNT)!);
    expect([alerts(), state('得闲茶炉')]).toEqual([[], 'found']);
  });

  it('says at once when a change was not saved, and goes on showing what is', async () => {
    await show('heyu', { heyu: { love: { 2289: true } } });
    host.broken = true;
    await click(toggle('地三鲜'));
    expect(toast.error.mock.calls).toEqual([['友邻记录保存失败，刚才的更改没有存下。']]);
    expect([state('地三鲜'), state('得闲茶炉')]).toEqual(['unknown', 'found']);
    // The banner speaks of collection marks that are lost when the client closes. This one is already.
    expect(alerts()).toEqual([]);
  });
});

describe('whose record the page shows', () => {
  const mine = { heyu: { love: { 2289: true } } };
  const theirs = { heyu: { like: { '#白色': true } } };

  it('is not asked for when there is nobody to choose', () => {
    expect(renderToStaticMarkup(React.createElement(AccountPicker, { accounts: [], selected: '', onSelect: vi.fn() }))).toBe('');
  });

  it('is not worth a word with one account', async () => {
    await show(null, mine);
    expect(marked('data-selected')).toBeUndefined();
  });

  it('is written there with several, and another one can be chosen', async () => {
    await show('heyu', mine, { [OTHER]: theirs });
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(ACCOUNT);
    expect(marked('data-selected')!.elements('button').map((option) => option.textContent)).toEqual(['UID 100000001 · 当前', 'UID 100000002']);
    await click(marked('data-option', OTHER)!);
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(OTHER);
    expect([state('得闲茶炉'), state('白色')]).toEqual(['unknown', 'found']);
    await click(toggle('地三鲜'));
    expect(host.records).toEqual({ [ACCOUNT]: mine, [OTHER]: { heyu: { like: { '#白色': true }, love: { 2010075: true } } } });
  });

  it('is the chosen one, also when a change is announced while it is being read', async () => {
    await show('heyu', mine, { [OTHER]: theirs });
    await React.act(async () => {
      showAccount(OTHER);
      changed();
      await useNeighborRecord.getState().load();
    });
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(OTHER);
    // It is remembered for the next time, although the game has another account.
    await React.act(async () => root.render(null));
    await open('heyu');
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(OTHER);
  });

  it('is in the header of the desktop page', async () => {
    host.records = { [ACCOUNT]: mine, [OTHER]: theirs };
    await open(null, 'page');
    expect(elements().find((element) => element.localName === 'header')!.elements().includes(marked('data-selected')!)).toBe(true);
  });

  it('is asked for by its key', async () => {
    host.asked.mockClear();
    showAccount(OTHER);
    await useNeighborRecord.getState().load();
    showAccount(null);
    expect(host.asked.mock.calls).toEqual([['/account-record?record=neighbors&accountKey=CN%3A100000002'], ['/account-record?record=neighbors']]);
  });

  it('stays the same while the page is open, whoever signs in to the game', async () => {
    await show('heyu', mine, { [OTHER]: theirs });
    host.account = marksHost.active = OTHER;
    await click(toggle('地三鲜'));
    await React.act(async () => changed()); // the host tells every page of the change
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(ACCOUNT);
    expect([state('地三鲜'), host.records[ACCOUNT].heyu.love[2010075]]).toEqual(['found', true]);
    expect(marked('data-selected')!.textContent).toContain('UID 100000002 · 当前');
    // Opened again, the page shows the account of the game.
    await React.act(async () => root.render(null));
    await open('heyu');
    expect(marked('data-selected')!.getAttribute('data-selected')).toBe(OTHER);
  });
});
