import { useCallback, useEffect, useRef, useState } from 'react';
import { apiGet } from '@/utils/hostClient';
import { isKnown, selectListed, watchRecordDirectory, type RecordDirectory } from './accountRecord';
import { showAccount, useAccounts, type RecordAccount } from './shownAccount';

/** Account choice used by the migration of marks saved before they belonged to an account. */
interface AccountChoice {
  accounts: readonly RecordAccount[];
  selected: string;
  onSelect: (account: string) => void;
}

/** Keep the choices that came with a record while its next read is pending. */
export function useAccountChoice(accounts: readonly RecordAccount[] | undefined): AccountChoice | null {
  const { shown } = useAccounts();
  // The record of the one just picked is still to be read, and the picker stays all the same
  const last = useRef(accounts);
  last.current = accounts ?? last.current;
  if (shown === null || !last.current?.length) return null;
  return { accounts: last.current, selected: shown, onSelect: showAccount };
}

/** The sidebar is always mounted, including when no record has been opened yet. */
export function useRecordDirectory() {
  const [directory, setDirectory] = useState<RecordDirectory | null>(null);
  const [failed, setFailed] = useState(false);
  const request = useRef(0);
  const { picked, shown, pinned } = useAccounts();
  const refresh = useCallback(async () => {
    const seq = ++request.current;
    try {
      const menu = await apiGet<RecordDirectory>('/record-accounts');
      if (seq !== request.current) return;
      setDirectory(menu);
      setFailed(false);
      const current = useAccounts.getState();
      const key = current.pinned && current.picked && isKnown(current.picked, menu.accounts) ? current.picked : null;
      if (current.shown !== (key ?? menu.account_key) || current.picked !== key || current.inUse !== menu.account_key) {
        selectListed(menu, key);
      }
    } catch {
      if (seq === request.current) setFailed(true);
    }
  }, []);
  useEffect(() => {
    void refresh();
    const stop = watchRecordDirectory(refresh);
    return () => { request.current++; stop(); };
  }, [refresh]);
  return {
    directory, failed, refresh, picked: pinned ? picked : null, shown,
    select: (key: string | null) => {
      if (directory && !failed) selectListed(directory, key);
    },
  };
}
