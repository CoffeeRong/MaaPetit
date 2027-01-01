import { act, createElement } from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { creatureHandbook, creatureRadiantHandbook } from '@/catalog/handbookCreatures';
import { showAccount } from '@/records/account/shownAccount';
import { useCreatureMarks } from '@/records/marks/store';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom } from './stubs/workbenchDom';

vi.mock('@/utils/hostClient', async (original) => (await import('./stubs/marksHost')).withMarks(await original<object>()));
vi.mock('@/utils/notifyToast', () => ({ notifyToast: vi.fn() }));

const [a, b] = creatureHandbook.ids;
let root: Root;
let page: ReturnType<typeof useCreatureMarks>;
const open = async () => {
  const Panel = () => { page = useCreatureMarks(true); return null; };
  await act(async () => root.render(createElement(Panel)));
};
const edit = async (id: string) => {
  let saved: Awaited<ReturnType<typeof page.toggleRadiant>>;
  await act(async () => { saved = await page.toggleRadiant(id); });
  return saved;
};

beforeEach(async () => {
  freshMarks();
  const dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} });
  const { createRoot } = await import('react-dom/client');
  root = createRoot(document.body.appendChild(document.createElement('div')));
});
afterEach(async () => {
  await act(async () => { root.unmount(); showAccount(null); });
  vi.unstubAllGlobals();
});

it('writes a new catch and its radiant mark in one request, and undoes both on the original account', async () => {
  const owner = marksHost.inUse(), other = 'CN:500000002';
  marksHost.accounts.push(other);
  marksHost.mark(creatureHandbook.id, [b], { account: other });
  await open();
  const saved = await edit(a);
  expect(saved?.on).toBe(true);
  expect(marksHost.asked).toEqual([{ account: owner, changes: { ticked: {
    [creatureHandbook.id]: { [a]: true }, [creatureRadiantHandbook.id]: { [a]: true },
  } } }]);
  expect(page.radiant).toEqual(new Set([a]));
  expect(page.marked).toEqual(new Set([a]));
  await act(async () => showAccount(other));
  expect(page.radiant).toEqual(new Set());
  expect(page.marked).toEqual(new Set([b]));
  await act(async () => { await saved!.undo(); });
  expect(marksHost.marked(creatureHandbook.id, owner)).toEqual([]);
  expect(marksHost.marked(creatureRadiantHandbook.id, owner)).toEqual([]);
  expect(page.account).toBe(other);
  expect(page.marked).toEqual(new Set([b]));
});

it('leaves previous marks intact on undo and refuses to clear a batch containing a radiant catch', async () => {
  marksHost.mark(creatureHandbook.id, [a, b]);
  await open();
  const saved = await edit(a);
  expect(marksHost.asked[0].changes.ticked).toEqual({ creatureRadiant: { [a]: true } });
  await act(async () => { expect(await page.mark([a, b], false)).toBe(false); });
  expect(marksHost.asked).toHaveLength(1);
  await act(async () => { await saved!.undo(); });
  expect(page.marked).toEqual(new Set([a, b]));
  expect(page.radiant).toEqual(new Set());
  await edit(a);
  const cleared = await edit(a);
  expect(cleared?.on).toBe(false);
  expect(page.marked).toEqual(new Set([a, b]));
  await act(async () => { await page.mark([a, b], false); await cleared!.undo(); });
  expect(page.marked).toEqual(new Set([a]));
  expect(page.radiant).toEqual(new Set([a]));
});

it('keeps both marks unknown after a failed read and rolls both back on a failed save', async () => {
  await open();
  marksHost.unwritable = 'disk full';
  expect(await edit(a)).toBeUndefined();
  expect(page.radiant).toEqual(new Set());
  expect(page.marked).toEqual(new Set());
  expect(page.notice?.tone).toBe('warning');
  marksHost.unwritable = null;
  await act(async () => marksHost.elsewhere(() => { marksHost.unreadable = 'offline'; }));
  expect(page.radiant).toBeNull();
  expect(page.marked).toBeNull();
  expect(await edit(a)).toBeUndefined();
  await act(async () => { expect(await page.mark([a], true)).toBe(false); });
  expect(marksHost.asked).toEqual([]);
});
