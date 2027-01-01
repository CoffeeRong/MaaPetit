import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { setLanguage } from '@/i18n';
import { clothingCatalog } from '@/catalog/clothingCatalog';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import { creatureCatalog, creatureHandbook, creatureRadiantHandbook, creatures } from '@/catalog/handbookCreatures';
import { CreatureWorkbenchModal } from '@/features/creatures/CreatureWorkbenchModal';
import { LivingHandbook } from '@/features/furniture-clothing/LivingHandbook';
import { inventoryOf } from './stubs/inventory';
import { freshMarks } from './stubs/marks';
import { marksHost } from './stubs/marksHost';
import { makeWorkbenchDom, WorkbenchEvent, type WorkbenchElement } from './stubs/workbenchDom';

const otherWrites = vi.hoisted(() => vi.fn());
vi.mock('@/components/items/HandbookItemIcon', () => ({ HandbookItemIcon: () => null }));
vi.mock('@/utils/hostClient', async () => {
  const { withRecords, toldRecord } = await import('./stubs/accountRecord');
  return (await import('./stubs/marksHost')).withMarks(withRecords({
    read: (name, key) => toldRecord(key ?? marksHost.inUse(), name === 'backpack' ? { inventory: inventoryOf() } : { wishes: {} }),
    change: otherWrites,
  }));
});

const winter = [...creatureCatalog('winter').values()];
const books = [creatureHandbook, furnitureCatalog, clothingCatalog];
let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;

beforeEach(async () => {
  freshMarks();
  vi.spyOn(Date, 'now').mockReturnValue(new Date(2026, 0, 15).getTime());
  otherWrites.mockClear();
  setLanguage('zh-CN');
  dom = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() });
  vi.stubGlobal('requestAnimationFrame', dom.scheduleFrame);
  vi.stubGlobal('cancelAnimationFrame', dom.cancelFrame);
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
});

afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  expect(otherWrites).not.toHaveBeenCalled();
});

const buttons = () => dom.document.body.elements('button');
const click = (el: WorkbenchElement) => React.act(async () => el.click());
const rightClick = async (el: WorkbenchElement) => {
  const event = new WorkbenchEvent('contextmenu');
  event.button = 2;
  await React.act(async () => { el.dispatchEvent(event); });
  expect(event.defaultPrevented).toBe(true);
};
const all = () => buttons().find((b) => b.getAttribute('data-progress-all') !== null)!;
const row = (id: string) => dom.document.body.elements().find((el) => el.getAttribute('data-progress-group') === id)!;
const group = (id: string) => row(id).elements('button').find((el) => el.getAttribute('data-progress-batch') !== null)!;
const count = (id: string) => Number(row(id).elements().find((el) => el.getAttribute('role') === 'progressbar')!.getAttribute('aria-valuenow'));
const undo = async (el: WorkbenchElement) => {
  expect(el.getAttribute('data-batch-action')).toBe('undo');
  expect(buttons().filter((b) => b.getAttribute('data-progress-undo') !== null)).toHaveLength(0);
  await click(el);
};

async function browse(catalog: typeof books[number]) {
  const props = { open: true, variant: 'page' as const, onClose: vi.fn() };
  const page = 'items' in catalog
    ? React.createElement(LivingHandbook, { ...props, catalog, title: '图鉴', browseLabel: '浏览', pillLabel: '收集' })
    : React.createElement(CreatureWorkbenchModal, props);
  await React.act(async () => root.render(page));
  await React.act(async () => dom.document.body.elements('input')[0].input('___empty___'));
}

it.each(books)('selects and clears the entire $id book despite an empty search and undoes only changed marks', async (book) => {
  const first = [...book.ids][0];
  marksHost.mark(book.id, [first, 'unknown-id']);
  await browse(book);
  await click(buttons().find((b) => b.textContent.includes(`1/${book.ids.size}`))!);
  const marked = () => new Set(marksHost.marked(book.id));
  expect(all().getAttribute('data-batch-action')).toBe('select');
  await click(all());
  expect(marked()).toEqual(new Set([...book.ids, 'unknown-id']));
  await undo(all());
  expect(marked()).toEqual(new Set([first, 'unknown-id']));
  await rightClick(all());
  expect(marked()).toEqual(new Set(['unknown-id']));
  await undo(all());
  expect(marked()).toEqual(new Set([first, 'unknown-id']));
  expect(marksHost.asked).toHaveLength(4);
  for (const { changes } of marksHost.asked) {
    expect(Object.keys(changes.ticked!)).toEqual([book.id]);
    expect(Object.keys(changes.ticked![book.id]).every((id) => book.ids.has(id))).toBe(true);
  }
});

it.each(books)('starts a fresh whole-book action when reopening $id after an external edit', async book => {
  const [first, second] = [...book.ids];
  marksHost.mark(book.id, [first]);
  await browse(book);
  const show = () => click(buttons().find(b => b.textContent.includes('/' + book.ids.size))!);
  await show();
  await click(all());
  expect(all().getAttribute('data-batch-action')).toBe('undo');
  await React.act(async () => dom.document.escape());
  await React.act(async () => marksHost.elsewhere(() => marksHost.mark(book.id, [second])));
  await show();
  expect(all().getAttribute('data-batch-action')).toBe('select');
  await rightClick(all());
  expect(marksHost.marked(book.id)).toEqual([]);
  await undo(all());
  expect(marksHost.marked(book.id)).toEqual([second]);
});

it.each(books)('has no $id progress actions before a successful read', async (book) => {
  marksHost.unreadable = 'unavailable';
  await browse(book);
  expect(buttons().some((b) => b.textContent.includes(`?/${book.ids.size}`))).toBe(false);
  expect(all()).toBeUndefined();
  expect(marksHost.asked).toHaveLength(0);
});

it.each([furnitureCatalog, clothingCatalog])('updates overlapping $id categories, sets and unlisted items without mixing groups', async (catalog) => {
  const sample = catalog.items.find((item) => item.set)!;
  const category = catalog.groups.find((g) => g.kinds.includes(sample.kind))!;
  const members = catalog.items.filter((item) => category.kinds.includes(item.kind));
  const set = catalog.sets.get(sample.set!)!;
  const unlisted = catalog.items.filter((item) => !item.set);
  const kept = String(unlisted[0].id);
  marksHost.mark(catalog.id, [kept]);
  await browse(catalog);
  await click(buttons().find((b) => b.textContent.includes(`1/${catalog.ids.size}`))!);
  const marked = () => new Set(marksHost.marked(catalog.id));
  await click(group(category.id));
  expect(marked()).toEqual(new Set([kept, ...members.map((item) => String(item.id))]));
  expect(count(sample.set!)).toBe(members.filter((item) => item.set === sample.set).length);
  await undo(group(category.id));
  await click(group(sample.set!));
  expect(marked()).toEqual(new Set([kept, ...set.map((item) => String(item.id))]));
  expect(count(category.id)).toBe(members.filter((item) => item.set === sample.set || String(item.id) === kept).length);
  await rightClick(group('?'));
  expect(marked()).toEqual(new Set(set.map((item) => String(item.id))));
  // Sets and unlisted pieces are disjoint. Both inline undo controls remain available.
  expect(group(sample.set!).getAttribute('data-batch-action')).toBe('undo');
  expect(group('?').getAttribute('data-batch-action')).toBe('undo');
  await rightClick(group('?'));
  expect(marked().has(kept)).toBe(true);
  await click(group('?'));
  expect(count('?')).toBe(unlisted.length);
  await undo(group('?'));
  expect(marked()).toEqual(new Set([kept, ...set.map((item) => String(item.id))]));
});

it('clears a creature set inside a selected category and restores both counts in place', async () => {
  const sample = winter.find((item) => item.set)!;
  const category = creatures.filter((item) => item.kind === sample.kind);
  const setId = `${sample.kind}:${sample.set}`;
  const set = category.filter((item) => item.set === sample.set);
  await browse(creatureHandbook);
  await click(buttons().find((b) => b.textContent.includes(`0/${creatures.length}`))!);
  await click(group(sample.kind));
  expect(count(setId)).toBe(set.length);
  expect(group(sample.kind).getAttribute('data-batch-action')).toBe('undo');
  await rightClick(group(setId));
  // The set changed some of the same creatures. An old category undo must not overwrite it.
  expect(group(sample.kind).getAttribute('data-batch-action')).toBe('select');
  expect(count(setId)).toBe(0);
  expect(count(sample.kind)).toBe(category.length - set.length);
  await undo(group(setId));
  expect(count(setId)).toBe(set.length);
  expect(new Set(marksHost.marked(creatureHandbook.id))).toEqual(new Set(category.map((item) => item.id)));
});

it('includes off-season creatures in the book, categories and sets, but never removes radiant marks', async () => {
  const spark = winter[0];
  const ordinary = winter.find(item => item.kind === spark.kind && item.set === spark.set && item.id !== spark.id)!;
  const hidden = creatures.filter(item => !creatureCatalog('winter').has(item.id)).map(item => item.id);
  expect([winter.length, hidden.length]).toEqual([255, 62]);
  const saved = hidden.slice(0, 31);
  const protectedIds = [spark.id, saved[0]];
  const before = [...saved, spark.id, ordinary.id];
  marksHost.mark(creatureHandbook.id, before);
  marksHost.mark(creatureRadiantHandbook.id, protectedIds);
  await browse(creatureHandbook);
  await click(buttons().find(b => b.textContent.includes('33/317'))!);
  const marked = () => new Set(marksHost.marked(creatureHandbook.id));
  const category = creatures.filter(item => item.kind === spark.kind);
  const set = category.filter(item => item.set === spark.set);
  for (const [control, scope] of [
    [all, creatures],
    [() => group(spark.kind), category],
    [() => group(`${spark.kind}:${spark.set}`), set],
  ] as const) {
    const members = new Set(scope.map(item => item.id));
    const removed = before.filter(id => members.has(id) && !protectedIds.includes(id));
    expect(removed).toContain(ordinary.id);
    await rightClick(control());
    expect(marked()).toEqual(new Set(before.filter(id => !removed.includes(id))));
    expect(marksHost.asked.at(-1)!.changes.ticked).toEqual({ creature: Object.fromEntries(removed.map(id => [id, false])) });
    await undo(control());
    expect(marked()).toEqual(new Set(before));
  }
  await click(all());
  expect(marked()).toEqual(new Set([...saved, ...creatureHandbook.ids]));
  await undo(all());
  expect(marked()).toEqual(new Set(before));
  expect(new Set(marksHost.marked(creatureRadiantHandbook.id))).toEqual(new Set(protectedIds));
  for (const { changes } of marksHost.asked) {
    expect(Object.keys(changes.ticked!)).toEqual([creatureHandbook.id]);
    expect(Object.keys(changes.ticked![creatureHandbook.id]).every(id => creatureHandbook.ids.has(id) && !protectedIds.includes(id))).toBe(true);
  }
});
