/**
 * A task that does what is on a list of the player's, like 「自动制作」: what is done is ticked off while the task goes on, and nothing
 * is done twice.
 *
 * The host goes on with a run whether the page that started it is still there or not. So the run is noted with the list from the moment
 * the host gets it, until nothing more can come of it: whichever page is opened next goes on with this one, and no other starts before.
 * Unlike a scan, whose finds the host keeps, it reads on after a stop, until the run is over: what was done just before the stop would
 * stay on the list, and be done again.
 */
import { notifyToast } from '@/utils/notifyToast';
import type { Reading } from '@/records/reading';
import { hasEnded, keepThenShow, newSession, polling, reportPage, type ReadReport, type ReportPage, type TaskReport } from './reportRun';

/** A run that was noted: the session it reports under, and what the host calls it. */
interface NotedRun {
  session: string;
  run: string;
}

/**
 * The list, and with it what was ticked off for the run. The two are saved in one write: with only one of them, a page that is opened again ticks off
 * too much, or too little. Which run was started is saved under a key of its own, so that it is still known when another page writes something older over the list.
 */
interface Checklist<R, List> {
  /** What is on it now. A run is prepared for what was on it when the player started it. */
  now: () => List;
  unsettled: () => NotedRun | null;
  /**
   * Note the run, provided that the list is still as it was `planned`: another page may have changed it while the run was prepared. If it is not `noted`, the host does
   * not get it: nobody would know of it after a reload, and all of it would be done again. The other two answers are texts of the page, which say why.
   */
  begin: (session: string, run: string, planned: List) => Promise<'noted' | 'changed' | 'notSaved'>;
  /** Tick off what the report says was done in this run. It says all that was done so far, and may come again, on another page as well. */
  tick: (session: string, report: R) => void;
  /**
   * The run is settled, and another may start. What the last report says that could be read is ticked off once more in the same write: another window may have written
   * over it since. Another page may still `tick` what it has read of the run.
   */
  finish: (session: string, report: R | null) => Promise<void>;
}

/** `texts` also has `lost`, for when nobody can say how much was done, `unread`, for when that cannot be read for the moment, and `changed` and `notSaved`, for when the run was not noted. */
interface ChecklistTask<R, List> extends ReportPage {
  read: ReadReport<R>;
  list: Checklist<R, List>;
  /** Take what the page still shows of the last run off it. */
  clear: () => void;
}

/** What else becomes of the report in the end, whichever way it came. null: there is none, or it cannot be read. */
type Ended<R> = (report: R | null) => Promise<void>;

export function createChecklistRun<R extends TaskReport & Reading, List>({ read, list, clear, ...page }: ChecklistTask<R, List>) {
  const { run, task, text, addLine, showLines } = reportPage(page);
  const { store } = page;
  const lastLine = (): string | undefined => store.getState().lines.slice(-1)[0];
  /** The session of which this page has said that its report cannot be read. */
  let unread: string | null = null;

  /** `last`: go on with this one instead of starting another. `again`: this page has said that its report cannot be read, and the player asks once more. */
  const go = (last: NotedRun | null, params: Record<string, unknown>, ended: Ended<R>, again: boolean): Promise<void> => run.start(async ({ signal, perform, follow, hostRuns }) => {
    const session = last?.session ?? newSession();
    const planned = list.now();
    let finished = false;
    let failure: string | null = null;
    let known: R | null = null;
    const take = (report: R | null): void => {
      showLines(report);
      if (!report) return;
      known = report;
      list.tick(session, report);
    };
    const poll = polling(() => read(session), take, () => finished);
    /** As it is now; undefined when it cannot be read. */
    const latest = async (): Promise<R | null | undefined> => {
      finished = true;
      try {
        const report = await read(session);
        take(report);
        return report;
      } catch {
        return undefined;
      }
    };
    clear();
    store.setState({ lines: [text('connecting')] });
    try {
      if (last) {
        await follow(last.run, poll);
        if (signal.aborted) failure = text('stopped');
      } else await perform({
        ...task(session, params),
        onSubmit: async (id) => {
          const outcome = await list.begin(session, id, planned);
          if (outcome !== 'noted') throw new Error(text(outcome));
        },
        poll,
        failureDetail: async () => {
          const report = await latest();
          return (hasEnded(report) && lastLine()) || text('failed');
        },
        onSuccess: async () => {
          if ((await latest())?.status !== 'succeeded') throw new Error(text('failed'));
          notifyToast('success', lastLine() ?? text('task'));
        },
        onError: (message, aborted) => { failure = aborted ? text('stopped') : message; },
      });
    } catch (error) {
      failure = error instanceof Error ? error.message : String(error);
    }
    const noted = list.unsettled();
    const open = noted?.session === session ? noted : null; // else another page has settled it
    // The host is asked first: only what is read after the run has ended is the last of it.
    const over = open !== null && (await hostRuns(open.run).catch(() => null)) === false;
    const report = await latest();
    // When nobody can say whose game it was, nothing of it is kept in anybody's records
    const whose = report?.kept?.outcome === 'saved' ? report.kept : report?.account ? { account: report.account } : null;
    await keepThenShow(whose, () => ended(report ?? null));
    // Not being able to read the report is not the same as there being none: then the run stays unsettled, for the next visit or another page to read it. When the
    // player asks again and it still cannot be read, it is given up, or no other run could ever start.
    const gaveUp = over && again && report === undefined;
    if (hasEnded(report) || (over && report !== undefined) || gaveUp) await list.finish(session, known);
    if (report && !hasEnded(report)) failure ??= text('failed');
    // Every report that is read replaces the log, so how the run ended is written last.
    if (failure) addLine(failure);
    if (report === undefined && list.unsettled()?.session === session) {
      unread = session;
      addLine(text('unread'));
    }
    // Watched from its start, a run without a report was over before anything was done. Any other time nobody can say how much was.
    if (gaveUp || (open && last && report === null)) addLine(text('lost'));
  });

  return {
    /** Goes on with the run that is not settled, if there is one, and starts another only when there is none. */
    start: (params: Record<string, unknown>, ended: Ended<R>): Promise<void> => {
      const last = list.unsettled();
      return go(last, params, ended, last?.session === unread);
    },
    /** When a page is opened: goes on with the run that is not settled, and does nothing when there is none. */
    resume: async (ended: Ended<R>): Promise<void> => {
      const last = list.unsettled();
      if (last) await go(last, {}, ended, false);
    },
    stop: run.stop,
    running: run.running,
  };
}
