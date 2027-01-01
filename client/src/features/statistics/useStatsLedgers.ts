import { useShownAccount } from '@/records/account/store';
/**
 * The ledgers that the statistics page shows, of fishing, beachcombing and insects: whose, as they stand, and what the player does to them. When they are read again,
 * which answer still counts when several are under way, and whose ledger is shown while a task runs, is decided here. The page only shows them.
 */
import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type SetStateAction } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import type { FishingStatsResponse } from '@/components/FishingReportPanel';
import { fishingInstance } from '@/hooks/useFishingOverlaySync';
import { useExplorationStore } from '@/services/explorationService';
import { onConnectionStatus } from '@/services/wsService';
import { gameDay, petitServerDayKey } from '@/stores/accountStateStore';
import { useAppStore } from '@/stores/appStore';
import {
  buildFishingStatsApiPath,
  formatStatsError,
  getSelectedFishingAccountKey,
  rememberSelectedFishingAccountKey,
  resolvePreferredAccountKey,
  sortFishingAccounts,
  type FishingClearTarget,
  type RemovableUidTarget,
} from '@/utils/fishingAccounts';
import { findRunLedger, runSession, sameSnapshot, scheduleSettlement, withReadTimeout } from '@/utils/harvestSnapshot';
import { buildHarvestStatsApiPath, mergeStatsAccounts, type HarvestStatsResponse, type StatsReportKind } from '@/utils/harvestStats';
import { apiGet, apiPost, query, watchJournal } from '@/utils/hostClient';
import { mark, tracing, useIslandTrace } from '@/utils/islandTrace';
import { isTauri } from '@/utils/paths';

// 切号时清空报表，但为账号标签保留各账本最近一次返回的账号列表。
// 有新响应就替换该列表（包括空列表），清空、移除及导出仍只使用实际加载的报表。
function useStatsLedger<T extends FishingStatsResponse | HarvestStatsResponse>() {
  return useReducer(
    (prev: { data: T | null; accounts?: T['accounts'] }, update: SetStateAction<T | null>) => {
      const data = typeof update === 'function' ? update(prev.data) : update;
      if (data === prev.data) return prev;
      return { data, accounts: data ? data.accounts : prev.accounts };
    },
    { data: null },
  );
}

export function useStatsLedgers(reportKind: StatsReportKind) {
  const { t } = useTranslation();
  const tauriRuntime = isTauri();
  const server = useAppStore(state => state.gameServer);
  const [todayKey, setTodayKey] = useState(() => petitServerDayKey(Date.now(), server));
  const anyTaskRunning = useAppStore((state) => state.instances.some((inst) => inst.isRunning));
  const multiAccountStats = useAppStore((state) => state.multiAccountStats ?? true);
  const shown = useShownAccount();
  const selectedRecord = multiAccountStats ? shown : null;
  const multiAccountStatsRef = useRef(multiAccountStats);
  multiAccountStatsRef.current = multiAccountStats;
  const assistRunning = useExplorationStore((state) => state.enabled && state.status === 'running');
  const liveActive = anyTaskRunning || assistRunning;
  const taskRun = useAppStore(state => state.instances.some(inst => inst.isRunning)
    ? fishingInstance(state)?.activeRunId : undefined);
  const residentRun = useExplorationStore(state => state.enabled && state.status === 'running' ? state.runId : undefined);

  const [{ data, accounts: fishingAccounts }, setData] = useStatsLedger<FishingStatsResponse>();
  const [{ data: harvestData, accounts: harvestAccounts }, setHarvestData] = useStatsLedger<HarvestStatsResponse>();
  const [selectedAccountKey, setSelectedAccountKey] = useState<string | null>(null);
  const selectedAccountKeyRef = useRef<string | null>(null);
  const prevMultiAccountStatsRef = useRef(multiAccountStats);
  const requestSeqRef = useRef(0);
  const [loading, setLoading] = useState(true);
  const [clearing, setClearing] = useState(false);
  const [removingUid, setRemovingUid] = useState(false);
  const [error, setError] = useState('');
  const [harvestError, setHarvestError] = useState('');

  const liveRun = taskRun ?? residentRun;
  // Preserve ownership only for the bounded stop reads, never for account selection.
  const settling = useRef<{ run: string; account: string | null } | null>(null);
  const liveRunRef = useRef({ run: liveRun, taskRun });
  liveRunRef.current = { run: liveRun, taskRun };

  const fetchStatsByKey = useCallback(async (accountKey: string | null, candidate = false) => {
    const path = buildFishingStatsApiPath('/fishing-stats', accountKey);
    return withReadTimeout(candidate
      ? query<FishingStatsResponse>('get_fishing_stats_readonly', path, { accountKey })
      : apiGet<FishingStatsResponse>(path));
  }, []);

  const fetchHarvestStatsByKey = useCallback(async (accountKey: string | null) => {
    return withReadTimeout(apiGet<HarvestStatsResponse>(buildHarvestStatsApiPath('/harvest-stats', accountKey)));
  }, []);

  const foregroundLoadSeqRef = useRef(0);
  // Background notifications never supersede a read, account switch or mutation.
  // Only the latest explicit operation may drain the single pending refresh.
  const background = useRef({ busy: false, pending: false });
  const loadStats = useCallback(
    async function load(silent = false, targetAccountKey?: string | null): Promise<void> {
      const queue = background.current;
      if (silent && targetAccountKey === undefined && queue.busy) {
        mark('stats', 'coalesced');
        queue.pending = true;
        return;
      }
      mark('stats', 'read');
      queue.busy = true;
      queue.pending = false;
      const seq = ++requestSeqRef.current;
      const owner = liveRunRef.current.run;
      const fgSeq = silent ? foregroundLoadSeqRef.current : ++foregroundLoadSeqRef.current;
      if (!silent) setLoading(true);
      try {
        const requestedKey =
          selectedRecord ?? (targetAccountKey !== undefined ? targetAccountKey : selectedAccountKeyRef.current);
        const [fishSettled, harvestSettled] = await Promise.allSettled([
          fetchStatsByKey(requestedKey),
          fetchHarvestStatsByKey(requestedKey),
        ]);
        if (seq !== requestSeqRef.current || owner !== liveRunRef.current.run) return;

        let fishRes = fishSettled.status === 'fulfilled' ? fishSettled.value : null;
        let harvestRes = harvestSettled.status === 'fulfilled' ? harvestSettled.value : null;

        if (!fishRes && !harvestRes) {
          if (fishSettled.status === 'rejected') setError(String(fishSettled.reason));
          if (harvestSettled.status === 'rejected') setHarvestError(String(harvestSettled.reason));
          return;
        }
        const mergedAccounts = mergeStatsAccounts(fishRes?.accounts, harvestRes?.accounts);
        const effectiveMultiAccount = multiAccountStatsRef.current;
        const explicit = !!selectedRecord || targetAccountKey !== undefined;
        const { run: runId, taskRun: activeTask } = liveRunRef.current;
        const day = petitServerDayKey(Date.now(), server);
        if (!explicit && effectiveMultiAccount && fishRes && runId && activeTask) {
          const valid = () => seq === requestSeqRef.current && runId === liveRunRef.current.run;
          const owned = await withReadTimeout(findRunLedger(fishRes, key => fetchStatsByKey(key, true),
            response => runSession(response.stats.days[day]?.sessions, runId)?.status === 'running', valid));
          if (!valid()) return;
          // Desktop candidate reads return only the requested account.
          if (owned && owned !== fishRes) fishRes = { ...owned, accounts: fishRes.accounts };
        }
        const activeFish = activeTask && runSession(fishRes?.stats.days[day]?.sessions, activeTask);
        const preferredKey = selectedRecord ?? resolvePreferredAccountKey(
          mergedAccounts,
          explicit || !fishRes || !harvestRes ? requestedKey :
            (activeFish && activeFish.status === 'running' ? fishRes.selected_key : null),
          fishRes?.selected_key ?? harvestRes?.selected_key,
          effectiveMultiAccount,
        );

        const refetchFish = fishRes !== null && preferredKey !== fishRes.selected_key;
        const refetchHarvest = harvestRes !== null && preferredKey !== harvestRes.selected_key;
        if (refetchFish || refetchHarvest) {
          const [fishRetry, harvestRetry] = await Promise.allSettled([
            refetchFish ? fetchStatsByKey(preferredKey) : Promise.resolve(fishRes),
            refetchHarvest ? fetchHarvestStatsByKey(preferredKey) : Promise.resolve(harvestRes),
          ]);
          if (seq !== requestSeqRef.current || owner !== liveRunRef.current.run) return;
          fishRes = fishRetry.status === 'fulfilled' ? fishRetry.value : null;
          harvestRes = harvestRetry.status === 'fulfilled' ? harvestRetry.value : null;
          if (fishRetry.status === 'rejected') setError(String(fishRetry.reason));
          if (harvestRetry.status === 'rejected') setHarvestError(String(harvestRetry.reason));
          if (fishRes?.selected_key !== preferredKey && harvestRes?.selected_key !== preferredKey) {
            return;
          }
        }

        const resolvedKey = preferredKey;
        if (fishRes?.selected_key !== resolvedKey) fishRes = null;
        if (harvestRes?.selected_key !== resolvedKey) harvestRes = null;
        selectedAccountKeyRef.current = resolvedKey;
        setSelectedAccountKey(resolvedKey);

        if (fishRes) {
          setData(prev => sameSnapshot(prev, fishRes) ? prev : fishRes);
          setError('');
        } else {
          setData(prev => prev?.selected_key === resolvedKey ? prev : null);
          if (fishSettled.status === 'rejected') setError(String(fishSettled.reason));
        }
        if (harvestRes) {
          setHarvestData(prev => sameSnapshot(prev, harvestRes) ? prev : harvestRes);
          setHarvestError('');
        } else {
          setHarvestData(prev => prev?.selected_key === resolvedKey ? prev : null);
          if (harvestSettled.status === 'rejected') setHarvestError(String(harvestSettled.reason));
        }
      } catch (err) {
        if (seq !== requestSeqRef.current || owner !== liveRunRef.current.run) return;
        setError(String(err));
      } finally {
        if (seq === requestSeqRef.current || (!silent && fgSeq === foregroundLoadSeqRef.current)) {
          setLoading(false);
        }
        if (seq === requestSeqRef.current) {
          queue.busy = false;
          if (queue.pending) void load(true);
        }
      }
    },
    [fetchHarvestStatsByKey, fetchStatsByKey, selectedRecord, server],
  );

  const finishMutation = useCallback((seq: number) => {
    if (seq !== requestSeqRef.current) return;
    setLoading(false);
    background.current.busy = false;
    if (background.current.pending) void loadStats(true);
  }, [loadStats]);

  const removeUid = useCallback(
    async (target: RemovableUidTarget) => {
      const seq = ++requestSeqRef.current;
      background.current.busy = true;
      settling.current = null;
      setRemovingUid(true);
      try {
        const res = await apiPost<{
          fishing: FishingStatsResponse;
          harvest: HarvestStatsResponse;
        }>('/stats-accounts/delete', {
          accountKey: target.key,
        });
        if (seq === requestSeqRef.current) {
          const merged = mergeStatsAccounts(res.fishing?.accounts, res.harvest?.accounts);
          if (getSelectedFishingAccountKey() === target.key) {
            rememberSelectedFishingAccountKey(null);
          }
          const effectiveMulti = multiAccountStatsRef.current;
          const nextKey = resolvePreferredAccountKey(
            merged,
            null,
            res.fishing?.selected_key ?? res.harvest?.selected_key,
            effectiveMulti,
          );
          selectedAccountKeyRef.current = nextKey;
          setSelectedAccountKey(nextKey);
          setData(res.fishing);
          setHarvestData(res.harvest);
          setError('');
          setHarvestError('');
          if (
            (res.fishing && res.fishing.selected_key !== nextKey) ||
            (res.harvest && res.harvest.selected_key !== nextKey)
          ) {
            void loadStats(true, nextKey);
          }
        }
        toast.success(t('stats.page.toast.removedUid', { label: target.label }));
      } catch (err) {
        toast.error(t('stats.page.toast.removeUidFailed', { error: formatStatsError(err) }));
      } finally {
        finishMutation(seq);
        setRemovingUid(false);
      }
    },
    [finishMutation, loadStats, t],
  );

  const clear = useCallback(
    async (target: FishingClearTarget, targetReportKind: StatsReportKind = 'fish') => {
      const seq = ++requestSeqRef.current;
      background.current.busy = true;
      settling.current = null;
      setClearing(true);
      try {
        if (targetReportKind === 'fish') {
          const res = await apiPost<FishingStatsResponse>(buildFishingStatsApiPath('/fishing-stats/clear', target.key));
          if (seq === requestSeqRef.current) {
            selectedAccountKeyRef.current = res.selected_key;
            setSelectedAccountKey(res.selected_key);
            setData(res);
            setError('');
          }
          toast.success(
            target.label && target.isScoped
              ? t('stats.page.toast.clearedScoped.fish', { label: target.label })
              : t('stats.page.toast.cleared.fish'),
          );
        } else {
          const res = await apiPost<HarvestStatsResponse>(
            buildHarvestStatsApiPath('/harvest-stats/clear', target.key, targetReportKind),
          );
          if (seq === requestSeqRef.current) {
            setHarvestData(res);
            setHarvestError('');
          }
          toast.success(
            target.label && target.isScoped
              ? t(`stats.page.toast.clearedScoped.${targetReportKind}`, { label: target.label })
              : t(`stats.page.toast.cleared.${targetReportKind}`),
          );
        }
      } catch (err) {
        toast.error(t('stats.page.toast.clearFailed', { error: formatStatsError(err) }));
      } finally {
        finishMutation(seq);
        setClearing(false);
      }
    },
    [finishMutation, t],
  );

  useEffect(() => {
    let disposed = false;
    if (selectedRecord && selectedRecord !== selectedAccountKeyRef.current) {
      settling.current = null;
      setData(null);
      setHarvestData(null);
      selectedAccountKeyRef.current = selectedRecord;
      setSelectedAccountKey(selectedRecord);
    }
    void loadStats();
    const refresh = () => { if (!disposed) void loadStats(true); };
    const fishing = watchJournal('fishing-stats-changed', refresh);
    const harvest = watchJournal('harvest-stats-changed', refresh);
    // The WebSocket immediately replays its current status on subscription.
    let offline = false;
    const reconnect = tauriRuntime ? undefined : onConnectionStatus(connected => {
      if (connected && offline) refresh();
      offline = !connected;
    });
    return () => {
      disposed = true;
      requestSeqRef.current++;
      background.current = { busy: false, pending: false };
      fishing();
      harvest();
      reconnect?.();
    };
  }, [loadStats, tauriRuntime, selectedRecord]);

  useEffect(() => {
    if (prevMultiAccountStatsRef.current === multiAccountStats) return;
    settling.current = null;
    prevMultiAccountStatsRef.current = multiAccountStats;
    const targetKey = multiAccountStats ? selectedRecord : 'default';
    if (targetKey === null) rememberSelectedFishingAccountKey(null);
    selectedAccountKeyRef.current = targetKey;
    setSelectedAccountKey(targetKey);
    void loadStats(false, targetKey);
  }, [loadStats, multiAccountStats, selectedRecord]);

  // An unchanged ledger may skip every React update, including across 06:00.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    function scheduleReset() {
      const shifted = gameDay(Date.now(), server);
      const now = shifted.getTime();
      const next = shifted.setUTCHours(24, 0, 0, 0) - now;
      timer = setTimeout(() => {
        const day = petitServerDayKey(Date.now(), server);
        if (day === todayKey) {
          // Early timer or wall-clock adjustment: no state change will re-arm the effect.
          scheduleReset();
          return;
        }
        setTodayKey(day);
        void loadStats(true);
      }, next);
    }
    setTodayKey(petitServerDayKey(Date.now(), server));
    scheduleReset();
    return () => clearTimeout(timer);
  }, [todayKey, loadStats, server]);

  // Let the existing journal queue merge stop retries, polls and commits.
  const previousLive = useRef({ active: liveActive, run: liveRun });
  useEffect(() => {
    const previous = previousLive.current;
    previousLive.current = { active: liveActive, run: liveRun };
    const refresh = () => void loadStats(true);
    const stopped = (previous.active && !liveActive) || (previous.run && !liveRun);
    if (tracing && stopped && previous.run && !liveRun) {
      settling.current = { run: previous.run, account: selectedAccountKeyRef.current };
    }
    if (previous.active !== liveActive || previous.run !== liveRun) refresh();
    const cancel = stopped ? scheduleSettlement(() => { mark('stats', 'recovery'); refresh(); }) : undefined;
    // A separate desktop can update the shore journal without a local task.
    const timer = liveActive || reportKind === 'shore' ? window.setInterval(() => {
      if (!background.current.busy && (liveActive || !document.hidden)) {
        mark('stats', 'recovery');
        refresh();
      }
    }, 5000) : undefined;
    // Last retry at 1500 ms, plus the bounded read and any queued read.
    const expire = tracing && stopped ? setTimeout(() => { settling.current = null; }, 8000) : undefined;
    return () => {
      clearTimeout(expire);
      settling.current = null;
      cancel?.();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [liveActive, liveRun, reportKind, loadStats]);

  const sessions = !selectedRecord || data?.selected_key === selectedRecord ? data?.stats.days[todayKey]?.sessions : undefined;
  const reportRun = taskRun
    ? (!selectedRecord || runSession(sessions, taskRun) ? taskRun : undefined)
    : (residentRun && runSession(sessions, residentRun) ? residentRun : undefined);
  const traceRun = liveRun ?? previousLive.current.run ?? (
    settling.current?.account === selectedAccountKey ? settling.current?.run : undefined
  );
  const tracedRow = !tracing || !traceRun ? undefined : reportKind === 'fish'
    ? runSession(data?.stats.days[todayKey]?.sessions, traceRun)
    : runSession(harvestData?.stats.kinds[reportKind]?.days?.[todayKey]?.sessions, traceRun);
  useIslandTrace('stats', reportKind, tracedRow?.session_id, tracedRow?.revision);

  const sortedAccounts = useMemo(
    () => sortFishingAccounts(mergeStatsAccounts(fishingAccounts, harvestAccounts)),
    [fishingAccounts, harvestAccounts],
  );
  const activeAccountKey =
    selectedRecord ?? selectedAccountKey ?? data?.selected_key ?? harvestData?.selected_key ?? 'default';
  const activeAccount = useMemo(
    () => sortedAccounts.find((acc) => acc.key === activeAccountKey) ?? null,
    [activeAccountKey, sortedAccounts],
  );

  return {
    todayKey, data: selectedRecord && data?.selected_key !== selectedRecord ? null : data,
    harvestData: selectedRecord && harvestData?.selected_key !== selectedRecord ? null : harvestData,
    error, harvestError, loading, clearing, removingUid, sortedAccounts, activeAccountKey, activeAccount, liveActive,
    /** The run whose session the report of the day follows */
    reportRun,
    loadStats, removeUid, clear,
  };
}
