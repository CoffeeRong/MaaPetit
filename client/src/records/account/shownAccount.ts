/**
 * Whose things the pages show. That is one account for all of them, and this file alone has it: the store of each record (`accountRecord.ts`) asks the
 * host for the record of that one, and gives away what it has as soon as the pages show another. So no page can put the wishes of one player beside
 * the backpack of another.
 *
 * As long as nobody is picked the pages go along with the game: they show the account in use. The host knows which that is, the same one for every
 * record (`account_in_use` in `maapetit-account/src/account_files.rs`). A manual sidebar choice survives game sign-ins and task results.
 */
import { create } from 'zustand';
import i18n from '@/i18n';
import { notifyToast } from '@/utils/notifyToast';
import { accountName } from './accountName';

/** An account the pages can show the things of. */
export interface RecordAccount {
  key: string;
  /** null for what was recorded before an account was known */
  uid: string | null;
  is_active: boolean;
}

/** Nobody outside this folder gets to it: they pick an account (`showAccount`) or take the choice there is (`useAccountChoice`) */
interface Accounts {
  /** Whose things the pages show; null until the host has said */
  shown: string | null;
  /** Whose game it is, as far as the host can tell */
  inUse: string | null;
  /** The account that was picked. The pages show it once the host has answered; null while they go along with the one in use */
  picked: string | null;
  /** Explicit sidebar selection, as opposed to showing a task result temporarily. */
  pinned?: boolean;
}

export const useAccounts = create<Accounts>(() => ({ shown: null, inUse: null, picked: null }));

/**
 * What a store asks the host for: the record of this account, or with null that of the one in use. Only the answer to the second, or for somebody who was
 * just picked, says whom the pages show. A store that goes along with the others asks by name, and its answer moves nobody: so they always come to rest.
 */
export interface Question {
  readonly account: string | null;
  /** Who was picked when it was asked */
  readonly picked: string | null;
  readonly number: number;
}

let questions = 0;
/** The question whose answer says who is in use. Another store may have asked before, and hear of it later */
let latest = 0;

/** `again`: the record was changed, and the pages stay with whom they show. Else a page was opened or a task has ended, and somebody else may be in the game */
export function question(again: boolean): Question {
  const { shown, picked } = useAccounts.getState();
  questions += 1;
  return { account: picked ?? (again ? shown : null), picked, number: questions };
}

/** The pages want somebody else's by now, or may do so */
export function isOutdated({ account, picked, number }: Question): boolean {
  const now = useAccounts.getState();
  if (picked !== now.picked) return true;
  return account === null ? number < latest : account !== (now.picked ?? now.shown);
}

/** The store of a record, which goes along with whom the pages show */
interface Follower {
  /** They are to show this account: give away what is somebody else's */
  leave: (account: string) => void;
  /** Ask once more, if what was asked last is outdated. `again`: as in `question` */
  ask: (again: boolean) => Promise<void>;
}
const stores = new Set<Follower>();
export const follow = (store: Follower): void => void stores.add(store);

/** The host has answered with the record of `told`. `accounts`: all there are, as far as it says so */
export function heard({ account, picked, number }: Question, told: string, accounts: readonly RecordAccount[]): void {
  const now = useAccounts.getState();
  if (picked !== now.picked) return; // somebody else was picked since, and is asked for already
  /** Somebody was picked whom it does not know (any more): then it shows the one in use as well */
  const isInUse = account === null || (picked !== null && told !== account);
  if (isInUse && number < latest) return;
  if (isInUse) latest = number;
  const shown = isInUse || picked !== null ? told : now.shown;
  const active = accounts.find((one) => one.is_active)?.key;
  // First nobody has anything of the other one any more, then the new one is shown: there is no moment at which the two are side by side
  if (shown !== null) for (const store of stores) store.leave(shown);
  useAccounts.setState({ shown, inUse: active ?? (isInUse ? told : now.inUse), picked: isInUse ? null : picked, pinned: isInUse ? undefined : now.pinned });
  if (shown !== now.shown) for (const store of stores) void store.ask(true);
}

/** The account record module verified this key against the host directory. Null resumes following the game. */
export function selectKnown(inUse: string, key: string | null) {
  const selected = key ?? inUse;
  // Release old data before changing the caption, including in an open editor.
  for (const store of stores) store.leave(selected);
  const before = useAccounts.getState();
  latest = ++questions;
  useAccounts.setState({ shown: selected, inUse, picked: key, pinned: key !== null || undefined });
  if (before.shown !== selected || before.picked !== key) {
    for (const store of stores) void store.ask(true);
  }
}

export const useShownAccount = () => useAccounts(state => state.shown);

/** Whether what the pages show is of whoever is in the game, as far as the host can tell. Not as long as nothing was read */
export function showsAccountInUse(): boolean {
  const { shown, inUse } = useAccounts.getState();
  return shown !== null && shown === inUse;
}

/**
 * All pages show the things of this account from now on, whoever signs in to the game; null: of the one in use again. Until the host has answered they stay
 * as they are.
 */
export function showAccount(account: string | null): void {
  if (account === useAccounts.getState().picked) return;
  useAccounts.setState({ picked: account, pinned: undefined });
  for (const store of stores) void store.ask(false);
}

/** A task writes to its detected account. Preserve a manual selection across scans. */
export function taskEnded({ account = null, in_use: inUse = account === null || account === useAccounts.getState().inUse }: { account?: string | null; in_use?: boolean }): void {
  const { picked, pinned } = useAccounts.getState();
  if (pinned && picked !== null) {
    if (account && picked !== account) {
      notifyToast('info', i18n.t('records.savedElsewhere', { account: accountName(account) }));
    }
    return;
  }
  showAccount(inUse ? null : account);
}
