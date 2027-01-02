/**
 * All records the pages show side by side are one account's, whoever is picked, whoever signs in to the game, and in whichever order the host answers. What a
 * single store does with its record is in `recordStores.test.ts`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { StoreApi } from 'zustand';
import type { AccountRecordState } from '@/records/account/accountRecord';
import { accountsOf, forget, toldRecord } from './stubs/accountRecord';

const [ANNA, BEN, CARL] = ['CN:100000001', 'CN:100000002', 'CN:100000003'];
interface Asked { record: string; account: string | null; answer: () => void; refuse: () => void }
/** A host that answers when the test says so: with what is so by then */
const host = vi.hoisted(() => ({ inUse: '', known: [] as string[], asked: [] as Asked[], tell: {} as Record<string, (() => void)[]> }));
vi.mock('@/utils/hostClient', async () => (await import('./stubs/accountRecord')).withRecords({
  read: (record, account) => new Promise((resolve, reject) => {
    host.asked.push({
      record, account, refuse: () => reject(new Error('offline')),
      answer: () => {
        // An account that it does not know gets nothing: the one in use is shown (`shown_for` in account_files.rs)
        const whose = account !== null && host.known.includes(account) ? account : host.inUse;
        resolve(toldRecord(whose, ROWS[record], { accounts: accountsOf(host.known, host.inUse) }));
      },
    });
  }),
  watch: (event, refresh) => { (host.tell[event] ??= []).push(refresh); },
}));

import i18n from '@/i18n';
import { accountName } from '@/records/account';
import { selectListed } from '@/records/account/accountRecord';
import { taskEnded, showAccount, useAccounts } from '@/records/account/shownAccount';
import { useCookingRecordStore } from '@/records/cooking/cookingRecordStore';
import { useIngredientGroupStore } from '@/records/ingredientGroups/ingredientGroupStore';
import { useBackpack } from '@/records/inventory/backpackStore';
import { useMarksStore } from '@/records/marks/handbookMarksStore';
import { useNeighborRecord } from '@/records/neighbors/neighborRecordStore';
import { useFootprints } from '@/records/footprints/store';
import { useWishlistStore } from '@/records/wishlist/wishlistStore';

const ROWS: Record<string, object> = {
  backpack: { inventory: {} }, cooking: { cooking_level: null, recipes: {}, collected_recipes: null }, ingredient_groups: { groups: [] },
  marks: { marks: {}, whole: {}, old_lists: {} }, neighbors: { found: {}, settled: {}, sent: {} }, footprints: { cards: {}, scan: null, sort: null }, wishlist: { wishes: {} },
};
type Store = StoreApi<AccountRecordState<object, never>>;
const STORES = { backpack: useBackpack, cooking: useCookingRecordStore, ingredient_groups: useIngredientGroupStore, marks: useMarksStore, neighbors: useNeighborRecord, footprints: useFootprints, wishlist: useWishlistStore } as unknown as Record<string, Store>;
/** Whose the record is that each store has */
const whose = () => Object.fromEntries(Object.entries(STORES).map(([name, store]) => [name, store.getState().record?.accountKey ?? null]));
const everybody = (account: string | null) => Object.fromEntries(Object.keys(STORES).map((name) => [name, account]));
const settled = async () => { for (let turn = 0; turn < 30; turn += 1) await Promise.resolve(); };
/** Until nobody asks anything more */
async function answerAll(): Promise<void> {
  for (; host.asked.length; await settled()) for (const { answer } of host.asked.splice(0)) answer();
}
const tell = (event: string) => host.tell[event].forEach((refresh) => refresh());

/** Two records of different accounts side by side, at any moment */
const mixed: object[] = [];
const watching = Object.values(STORES).map((store) => store.subscribe(() => {
  const shown = new Set(Object.values(whose()).filter((account) => account !== null));
  if (shown.size > 1 || (shown.size && !shown.has(useAccounts.getState().shown!))) mixed.push({ ...whose(), shown: useAccounts.getState().shown });
}));

/** No page has read anything yet */
function startAnew(): void {
  for (const store of Object.values(STORES)) forget(store);
  host.asked.length = 0;
  mixed.length = 0;
}
beforeEach(() => {
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
  Object.assign(host, { inUse: ANNA, known: [ANNA, BEN, CARL] });
  startAnew();
});
afterEach(() => {
  expect(mixed).toEqual([]);
  vi.unstubAllGlobals();
});
const openAll = () => Object.values(STORES).forEach((store) => void store.getState().load());

describe('whose things the pages show', () => {
  it('clears the previous records immediately, pins only explicit choices and ignores superseded responses', async () => {
    const directory = { account_key: ANNA, accounts: [ANNA, BEN, CARL].map(key => ({ key, uid: key.slice(3), is_active: key === ANNA })) };
    openAll();
    await answerAll();
    selectListed(directory, 'unknown');
    expect(whose()).toEqual(everybody(ANNA));
    selectListed(directory, CARL);
    expect(whose()).toEqual(everybody(null));
    selectListed(directory, BEN);
    host.asked.reverse();
    await answerAll();
    taskEnded({ account: ANNA, in_use: true });
    expect(useAccounts.getState().picked).toBe(BEN);
    expect(whose()).toEqual(everybody(BEN));
    selectListed(directory, null);
    await answerAll();
    expect(whose()).toEqual(everybody(ANNA));
    taskEnded({ account: CARL, in_use: false });
    await answerAll();
    taskEnded({ account: ANNA, in_use: true });
    await answerAll();
    expect(whose()).toEqual(everybody(ANNA));
  });
  it('is said by the first record that is read, and all others are of the same account', async () => {
    openAll();
    expect(host.asked.map(({ account }) => account)).toEqual(Object.values(everybody(null)));
    await answerAll();
    expect([whose(), useAccounts.getState()]).toEqual([everybody(ANNA), { shown: ANNA, inUse: ANNA, picked: null }]);
  });

  it('is whoever was picked on one page, for all of them, whoever signs in to the game, until they go along with the game again', async () => {
    openAll();
    await answerAll();
    showAccount(BEN);
    expect([whose(), useAccounts.getState().shown]).toEqual([everybody(ANNA), ANNA]); // until the host has answered
    await answerAll();
    expect(whose()).toEqual(everybody(BEN));
    host.inUse = CARL;
    tell('records-written');
    await answerAll();
    expect([whose(), useAccounts.getState()]).toEqual([everybody(BEN), { shown: BEN, inUse: CARL, picked: BEN }]);
    showAccount(null);
    await answerAll();
    expect(whose()).toEqual(everybody(CARL));
  });

  it('stays the same when a record was changed, also by the time that somebody else is in the game', async () => {
    openAll();
    await answerAll();
    host.inUse = BEN;
    tell('account-record-changed');
    await answerAll();
    expect([whose(), useAccounts.getState()]).toEqual([everybody(ANNA), { shown: ANNA, inUse: BEN, picked: null }]);
    // The next page that is opened goes along with the game, and takes the others with it
    void useWishlistStore.getState().load();
    await answerAll();
    expect(whose()).toEqual(everybody(BEN));
  });

  it('is nobody that the host does not know (any more): then it is the one in use', async () => {
    openAll();
    await answerAll();
    host.known = [ANNA, BEN];
    showAccount(CARL);
    await answerAll();
    expect([whose(), useAccounts.getState()]).toEqual([everybody(ANNA), { shown: ANNA, inUse: ANNA, picked: null }]);
  });

  it('comes to rest also with a host that says something else each time', async () => {
    // It never does. If it did, the pages would ask it without end
    const real = ROWS.backpack;
    host.known = [];
    openAll();
    for (let round = 0; host.asked.length; round += 1, await settled()) {
      expect(round).toBeLessThan(9);
      for (const { answer } of host.asked.splice(0)) { host.inUse = [ANNA, BEN, CARL][round % 3]; answer(); }
    }
    expect(ROWS.backpack).toBe(real);
  });

  it('asks only for the records that a page has opened', async () => {
    void useBackpack.getState().load();
    await answerAll();
    showAccount(BEN);
    expect(host.asked.map(({ record, account }) => [record, account])).toEqual([['backpack', BEN]]);
    await answerAll();
    expect(whose()).toEqual({ ...everybody(null), backpack: BEN });
  });

  it('leaves a record out that cannot be read for that account, instead of keeping the one of the other', async () => {
    openAll();
    await answerAll();
    showAccount(BEN);
    for (; host.asked.length; await settled()) for (const { record, answer, refuse } of host.asked.splice(0)) (record === 'wishlist' ? refuse : answer)();
    expect([whose(), useWishlistStore.getState().error]).toEqual([{ ...everybody(BEN), wishlist: null }, 'offline']);
  });

  it('never mixes two accounts, in whichever order the host answers', async () => {
    // Forty stories of picks, players who come and go, pages that open and answers that take their time or never come
    for (let story = 1; story <= 40; story += 1) {
      let seed = story;
      const next = (count: number) => { seed = (seed * 48271) % 2147483647; return seed % count; };
      const some = <T>(list: readonly T[]) => list[next(list.length)];
      startAnew();
      openAll();
      for (let step = 0; step < 60; step += 1) {
        const does = next(10);
        if (does < 6 && host.asked.length) {
          const [asked] = host.asked.splice(next(host.asked.length), 1);
          if (next(12)) asked.answer(); else asked.refuse();
        } else if (does === 6) host.inUse = some(host.known);
        else if (does === 7) showAccount(some([ANNA, BEN, CARL, null]));
        else if (does === 8) void some(Object.values(STORES)).getState().load();
        else tell(some(['records-written', 'account-record-changed']));
        await settled();
      }
      tell('records-written');
      await answerAll();
      const { picked } = useAccounts.getState();
      expect([whose(), mixed], `story ${story}`).toEqual([everybody(picked ?? host.inUse), []]);
    }
  });
});

it('tells the player of an account without the middle of its UID, and has a name for what was recorded before any was known', () => {
  expect([ANNA, 'default'].map(accountName)).toEqual(['UID 100***001', i18n.t('cookingWorkbench.accountDefault')]);
});

it('watches all stores there are', () => expect(watching).toHaveLength(Object.keys(ROWS).length));

it('knows every record by a name of the player, in every language', () => {
  const texts = import.meta.glob<{ default: { names: Record<string, string> } }>('../src/i18n/locales/records/*.ts', { eager: true });
  expect(Object.keys(texts)).toHaveLength(6);
  for (const [file, { default: { names } }] of Object.entries(texts)) expect(Object.keys(names).sort(), file).toEqual(Object.values(STORES).map((store) => store.getState().name).sort());
});
