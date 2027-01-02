/**
 * Running a task in the game from a page, whichever task it is: once at a time, with a stop, and with a way back to it for a page that
 * was loaded again. Take the first that fits:
 *
 * - `createScanRun`: it reads something in the game. The host keeps what it found, and the page shows that.
 * - `createChecklistRun`: it does what is on a list of the player's, and what is done comes off the list while it goes on.
 * - `createReportRun`: it writes a report, and the page does something with it in the end.
 * - `createWorkbenchRun`: any other.
 *
 * Which task it is, and what becomes of it for the player, stands in `flows/`, a file for each. That what it found or made is seen in the end is the same for all of
 * them: once it is kept they tell `records/account` for whom it was (`taskEnded`), and the open pages read their records again by themselves. A flow that has to ask
 * the player first for whom it is says so with `foundFor` and `keepFor` of `createReportRun`.
 */
export { createWorkbenchRun, type WorkbenchRunner, type WorkbenchTask } from './workbenchRun';
export { createReportRun, linesOf, reportReader, type RunProgress, type TaskReport } from './reportRun';
export { createChecklistRun } from './checklistRun';
export { createScanRun, scanOptions } from './scanRun';
