import { creatureHandbook } from '@/catalog/handbookCreatures';
import { cropHandbook } from '@/catalog/handbookCrops';
import { flowerHandbook } from '@/catalog/handbookFlowers';
import { furnitureCatalog } from '@/catalog/furnitureCatalog';
import type { AccountRecord } from '@/records/account';
import { showAccount, type RecordAccount } from '@/records/account/shownAccount';
import type { MarksRecord } from '@/records/marks/handbookMarks';
import { loadMarks, saveMarks, tick, useMarksStore } from '@/records/marks/handbookMarksStore';
import { ME, type RecordPages } from '../pages';

type Told = MarksRecord & { account_key: string; accounts?: RecordAccount[]; left_out?: number };
const AT = '2026-12-25T00:00:00Z';
const CREATURES = { creature: { 41002: AT, 41006: AT } };
const OTHERS = { crop: { 30214: AT }, furniture: { 1128: AT } };
/** As long as the account has no old list of the flowers */
const UNMARKED = { flower: ['daisy:yellow'] };
const NEW_HERE = 'CN:500000002';
const NOBODY: RecordAccount = { key: 'default', uid: null, is_active: false };
const MINE: RecordAccount = { key: ME, uid: '500000001', is_active: true };

/** What a flow was told that is about to save something for an account, until a page is told something again */
let toFlow: AccountRecord<MarksRecord> | null = null;
const flow = async (account: string) => { toFlow = await useMarksStore.getState().read(account); };
const page = (what: () => Promise<unknown>) => async () => { toFlow = null; await what(); };
const pick = (account: string) => { showAccount(account); return loadMarks(); };

export default {
  open: () => loadMarks(),
  changes: [
    // The player, before anybody knows whose game it is
    [page(() => tick(creatureHandbook, { add: ['41002', '41006'], remove: [] })),
      { account_key: 'default', accounts: [NOBODY], marks: CREATURES, whole: { creature: true }, old_lists: {} } satisfies Told],
    // A task has read an account. What was ticked will be theirs, and is not yet
    [() => flow(ME), { account_key: ME, accounts: [NOBODY], marks: CREATURES, whole: { creature: true }, old_lists: {} } satisfies Told],
    // Once somebody plays, nothing of it is for anybody else
    [() => flow(NEW_HERE), { account_key: NEW_HERE, accounts: [MINE, NOBODY], marks: {}, whole: {}, old_lists: {} } satisfies Told],
    [page(() => pick(ME)), { account_key: ME, accounts: [MINE], marks: CREATURES, whole: { creature: true }, old_lists: {} } satisfies Told],
    // The album, which showed all of the crops and the flowers, and a piece of furniture that was made
    [page(() => saveMarks(ME, {
      seen: [{ handbook: cropHandbook, ids: [30214] }, { handbook: flowerHandbook, ids: ['daisy:yellow'] }, { handbook: furnitureCatalog, ids: ['1128'] }],
      whole: { crop: true, flower: true },
    })), {
      account_key: ME, marks: { ...CREATURES, flower: { 'daisy:yellow': AT }, ...OTHERS },
      whole: { creature: true, crop: true, flower: true, furniture: false }, old_lists: {},
    } satisfies Told],
    // No flower is left, and that is not the same as nobody having marked one. Then somebody is picked whom the host does not have: that shows whoever plays
    [page(() => tick(flowerHandbook, { add: [], remove: ['daisy:yellow'] }).then(() => pick(NEW_HERE))),
      { account_key: ME, marks: { ...CREATURES, ...OTHERS }, whole: { creature: true, crop: true, flower: true, furniture: false }, old_lists: UNMARKED } satisfies Told],
    // The album again: there are more fish than are marked, with a name that nobody could read
    [page(() => saveMarks(ME, { whole: { 'creature/fish': false } })), {
      account_key: ME, marks: { ...CREATURES, ...OTHERS },
      whole: { creature: true, 'creature/fish': false, crop: true, flower: true, furniture: false }, old_lists: UNMARKED,
    } satisfies Told],
    // What two browsers have kept from before each account had its own: what the player has unmarked stays so, and of each handbook only the first list counts
    [page(async () => {
      const { save } = useMarksStore.getState();
      await save(ME, { old: {
        creature: { things: ['41006', '41009'], whole: true }, crop: { things: [], whole: true }, flower: { things: ['daisy:white', 'daisy:yellow'], whole: true },
        islet: { things: ['heartsea'], whole: false },
      } });
      await save(ME, { old: { islet: { things: ['glasswater'], whole: false } } });
    }), {
      account_key: ME, marks: { creature: { ...CREATURES.creature, 41009: AT }, flower: { 'daisy:white': AT }, islet: { heartsea: AT }, ...OTHERS },
      whole: { creature: true, 'creature/fish': false, crop: true, flower: true, furniture: false, islet: false }, old_lists: { creature: AT, crop: AT, flower: AT, islet: AT },
    } satisfies Told],
    [page(() => tick(creatureHandbook, { add: ['41010'], remove: [] })),
      { account_key: ME, marks: { creature: { 41010: AT, 'of a later version': AT } }, whole: { creature: true }, old_lists: {}, left_out: 1 } satisfies Told],
    [page(() => useMarksStore.getState().save(ME, {
      ticked: { creature: { 41002: false, 41006: false, 41001: false } }, unmark_before: AT,
    })), {
      account_key: ME, marks: { creature: { 41006: AT, 41001: '2026-12-24T00:00:00Z' }, creatureRadiant: { 41001: '2026-12-24T00:00:00Z' } },
      whole: { creature: true, creatureRadiant: false }, old_lists: { creature: ['41002'] },
    } satisfies Told],
  ],
  shown: () => {
    const { accountKey, accounts, marks, whole, old_lists, leftOut } = toFlow ?? useMarksStore.getState().record!;
    return { account_key: accountKey, accounts, marks, whole, old_lists, left_out: leftOut };
  },
} satisfies RecordPages;
