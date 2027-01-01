/** There is one stock, and the kitchen goes by it like every other page: what one of them types in, the others show at once, and nothing of it is in the cooking record */
import * as React from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { accountsOf, forget, toldRecord } from './stubs/accountRecord';
import { inventoryOf, partlyKnown } from './stubs/inventory';
import { makeWorkbenchDom, type WorkbenchElement } from './stubs/workbenchDom';

const host = vi.hoisted(() => ({
  records: {} as Record<string, object>,
  /** The one in use first */
  accounts: ['CN:1'],
  asked: [] as unknown[],
  /** What becomes of a change */
  change: vi.fn(),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/utils/hostClient', async () => (await import('./stubs/accountRecord')).withRecords({
  read: (record, account) => {
    if (!host.records[record]) throw new Error(`the ${record} record is broken`);
    return toldRecord(account ?? 'CN:1', host.records[record], { accounts: accountsOf(host.accounts, 'CN:1') });
  },
  change: (record, account, changes) => { host.asked.push([record, account, changes]); return host.change(); },
}));

import { CookingWorkbenchModal } from '@/features/cooking/CookingWorkbenchModal';
import { showAccount, useAccounts } from '@/records/account/shownAccount';
import i18n from '@/i18n';
import { cookingDetails, recipeByName } from '@/catalog/handbookCooking';
import { useCookingRecordStore } from '@/records/cooking/cookingRecordStore';
import { loadBackpack, setMaterialCount, useBackpack } from '@/records/inventory/backpackStore';
import { heldCount } from '@/records/inventory/inventory';
import { useRecipeStatuses, type RecipeStatuses } from '@/records/recipeStatus/useRecipeStatuses';

const soup = recipeByName.get('菌菇汤')!;
const ingredients = [...new Set(cookingDetails[soup.name]!.slotItems!.map(([first]) => first))];
const [first, ...others] = ingredients;
const WOOD = '30104';
const stock = (count: number) => inventoryOf({ ...Object.fromEntries(others.map((id) => [id, [9]])), [first]: [count], [WOOD]: [120] });

let dom: ReturnType<typeof makeWorkbenchDom>;
let root: Root;
/** What a kitchen page has, and how many of something a page about furniture shows */
let kitchen: RecipeStatuses;
let held: (id: string) => number;
beforeEach(async () => {
  dom = makeWorkbenchDom();
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', dom.document);
  vi.stubGlobal('window', dom.document.defaultView);
  forget(useBackpack);
  forget(useCookingRecordStore);
  Object.assign(host, { asked: [], accounts: ['CN:1'], records: { cooking: { cooking_level: 7, recipes: {} }, backpack: { inventory: stock(0) } } });
  const { createRoot } = await import('react-dom/client');
  root = createRoot(dom.document.body.appendChild(dom.document.createElement('div')) as unknown as HTMLElement);
  const Page = () => {
    kitchen = useRecipeStatuses();
    const inventory = useBackpack((state) => state.record?.inventory ?? null);
    held = (id) => heldCount(inventory, id).known;
    return null;
  };
  await React.act(async () => root.render(React.createElement(Page)));
});
afterEach(async () => {
  await React.act(async () => root.unmount());
  vi.unstubAllGlobals();
});
const open = () => React.act(async () => void await Promise.all([useCookingRecordStore.getState().load(), loadBackpack()]));
const cookable = () => kitchen.of(soup.id).cookable;

it('is what the kitchen and the other pages show, also while a number that was typed in is being saved', async () => {
  expect([kitchen.inventory, cookable(), held(WOOD)]).toEqual([null, null, 0]);
  await open();
  expect([cookable(), held(first), held(WOOD)]).toEqual([false, 0, 120]);
  let answer!: (told: object) => void;
  host.change.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
  let saving!: Promise<boolean>;
  await React.act(async () => { saving = setMaterialCount(first, [3]); });
  expect([cookable(), held(first), host.asked]).toEqual([true, 3, [['backpack', 'CN:1', { [first]: [3] }]]]);
  await React.act(async () => { answer(toldRecord('CN:1', { inventory: stock(2) })); await saving; });
  expect([await saving, cookable(), held(first)]).toEqual([true, true, 2]);
});

it('goes back to what it was when a number was not saved, on all pages', async () => {
  await open();
  host.change.mockRejectedValue(new Error('disk full'));
  await React.act(async () => expect(await setMaterialCount(first, [3])).toBe(false));
  await vi.waitFor(() => expect([cookable(), held(first)]).toEqual([false, 0]));
});

it('is not known before anybody looked, and the level and the dishes do not depend on it', async () => {
  // The rest of the backpack was scanned: that says nothing of the ingredients
  host.records.backpack = { inventory: partlyKnown({ [WOOD]: [120] }, { updated_at: null }) };
  await open();
  expect([kitchen.inventory, cookable(), held(WOOD)]).toEqual([null, null, 120]);
  delete host.records.backpack;
  await React.act(async () => void await loadBackpack());
  expect(useBackpack.getState().error).toContain('broken');
  expect([useCookingRecordStore.getState().record?.cooking_level, kitchen.statusById.size > 0]).toEqual([7, true]);
});

const recipeToolbar = () => dom.document.body.elements('div').find((element) => element.getAttribute('data-handbook-toolbar') !== null)!;

it.each(['page', 'modal'] as const)('keeps the level and hides the only account on recipes (%s)', async (variant) => {
  await React.act(async () => root.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => undefined, variant })));
  const toolbar = recipeToolbar();
  expect(toolbar.elements('label').find(el => el.textContent.includes(i18n.t('cookingWorkbench.cookingLevel')))?.elements('input')[0]?.value).toBe('7');
  expect(toolbar.elements('input').some(el => el.getAttribute('placeholder') === i18n.t('cookingWorkbench.searchPlaceholder'))).toBe(true);
  expect(toolbar.elements('button').filter(el => el.getAttribute('data-cooking-sync-station') !== null)).toHaveLength(1);
  expect(dom.document.body.textContent).not.toContain(i18n.t('cookingWorkbench.accountUid', { uid: '1' }));
});

it.each(['page', 'modal'] as const)('follows the sidebar with no duplicate picker, on each tab that has a number of it (%s)', { timeout: 15000 }, async (variant) => {
  host.accounts = ['CN:1', 'CN:2'];
  await React.act(async () => root.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => undefined, variant })));
  const body = () => dom.document.body.elements() as WorkbenchElement[];
  const picker = () => body().filter((element) => element.getAttribute('aria-label')?.startsWith(i18n.t('records.account')));
  const tab = (name: string) => React.act(async () => body().find((element) => element.localName === 'button' && element.textContent.startsWith(i18n.t(`cookingWorkbench.${name}`)))!.click());
  expect(picker()).toHaveLength(0);
  const named = async (name: string) => { await tab(name); return [picker().length, useAccounts.getState().shown]; };
  const tabs = ['tabInventory', 'tabAutoCook', 'tabExplore'];
  for (const name of tabs) expect(await named(name), name).toEqual([0, 'CN:1']);
  await React.act(async () => showAccount('CN:2'));
  for (const name of ['tabRecipes', ...tabs]) expect(await named(name), name).toEqual([0, 'CN:2']);
});

it('keeps unclaimed records reachable even when the cooking record cannot be read', async () => {
  host.accounts = ['CN:1', 'default'];
  delete host.records.cooking;
  await React.act(async () => root.render(React.createElement(CookingWorkbenchModal, { open: true, onClose: () => undefined, variant: 'page' })));
  expect(useAccounts.getState().shown).toBe('CN:1');
  await React.act(async () => showAccount('default'));
  expect(useAccounts.getState().shown).toBe('default');
});
