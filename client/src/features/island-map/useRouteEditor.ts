import { useEffect, useRef, useState } from 'react';
import type { IslandSummary } from '@/island/minimapTypes';
import { pointShifted, useIslandRoute, type RoutePreview } from '@/island/islandRoute';
import { contains, type Point } from './geometry';
import { emptyDraft, MAX_POINTS, type Draft } from './routeDraft';

type Review = { draft: Draft; edits: number; preview: RoutePreview; simulated: boolean };

export function useRouteEditor(island: IslandSummary, edits: number, hasBlocks: boolean, player?: Point | null, devMode = false) {
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const [history, setHistory] = useState<Draft[]>([]);
  const [review, setReview] = useState<Review>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [legacy, setLegacy] = useState(false);
  const [replaceAt, setReplaceAt] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const operation = useRef(0);
  const route = useIslandRoute(island, edits);
  const { status, active, sameMap, changing, control } = route;
  const liveStart = player && contains(island, player) ? player : null;
  const following = useRef<{ original: Draft; session: string; seq: number; cursor: number; dirty: boolean } | undefined>(undefined);
  const [stale, setStale] = useState(false);
  const [dismissed, setDismissed] = useState('');
  const checked = !stale && review?.draft === draft && review.edits === edits ? review : undefined;
  const legacyAllowed = devMode && !active && !hasBlocks && draft.goals.length === 1 && draft.passes === 1 && !draft.returnToStart;
  const canLaunch = island.has_scan && !!checked && !pending && (changing || !active)
    && (!legacy || legacyAllowed);
  const passesAllowed = Math.min(20, Math.floor(256 / Math.max(1, draft.goals.length)));
  const changes = checked?.preview.goals.map((goal, i) => pointShifted(goal, draft.goals[i], island.tile_px)) ?? [];

  const invalidate = () => {
    operation.current++;
    setPending(false);
    setReview(undefined);
    setError('');
    setNotice('');
    setReplaceAt(null);
  };
  useEffect(() => {
    invalidate();
    return () => { operation.current++; };
  }, [edits]);
  useEffect(() => { if (!legacyAllowed) setLegacy(false); }, [legacyAllowed]);

  // The receipt is the only source of unfinished visits, including patrol
  // returns. Keep the user's original route for reuse after the run.
  function syncRemaining() {
    if (!changing || !status) return;
    const remaining = status.pending_goals ?? [];
    following.current = { original: following.current?.original ?? draft, session: status.session_id,
      seq: status.seq, cursor: status.done + status.skipped, dirty: false };
    invalidate();
    setStale(false);
    setHistory([]);
    setDraft({ ...emptyDraft(), goals: remaining.length <= MAX_POINTS ? remaining : [] });
    if (remaining.length > MAX_POINTS) setNotice('largePatrol');
  }

  useEffect(() => {
    const current = following.current;
    if (changing && status) {
      if (!current || current.session !== status.session_id || current.seq !== status.seq) {
        syncRemaining();
      } else if (current.cursor !== status.done + status.skipped) {
        if (!current.dirty) syncRemaining();
        else {
          invalidate();
          setStale(true);
        }
      }
    } else if (current && (!active || !sameMap)) {
      invalidate();
      setDraft(current.original);
      following.current = undefined;
      setStale(false);
      setHistory([]);
    }
  }, [status, changing, sameMap, active]);

  function edit(next: Draft) {
    if (next.goals.length > MAX_POINTS) return setError('TooManyGoals');
    if (next.goals.length * next.passes > 256) return setError('TooManyVisits');
    if (draft === next) return setNotice('alreadyOptimized');
    invalidate();
    if (!active && status) setDismissed(status.session_id);
    if (following.current) following.current.dirty = true;
    setHistory((previous) => [...previous.slice(-39), draft]);
    setDraft(next);
  }
  function undo() {
    if (!history.length) return;
    invalidate();
    setDraft(history[history.length - 1]);
    setHistory(history.slice(0, -1));
  }
  function add(point: Point) {
    const coord = { x: point.x, y: point.y };
    if (replaceAt != null) {
      edit({ ...draft, goals: draft.goals.map((item, i) => i === replaceAt ? coord : item) });
      return;
    }
    const last = draft.goals[draft.goals.length - 1];
    if (last && !pointShifted(coord, last, island.tile_px)) return;
    edit({ ...draft, goals: [...draft.goals, coord] });
  }
  async function rehearse() {
    if (!draft.goals.length || pending) return;
    const token = ++operation.current;
    setPending(true);
    setError('');
    setReview(undefined);
    setNotice('');
    const start = draft.start ?? liveStart ?? { x: island.pano_w / 2, y: island.pano_h / 2 };
    try {
      const preview = await route.preview(draft.goals, start, draft.passes, draft.returnToStart);
      if (operation.current === token) setReview({ draft, edits, preview, simulated: !draft.start && !liveStart });
    } catch (err) {
      if (operation.current === token) setError(String(err));
    } finally {
      if (operation.current === token) setPending(false);
    }
  }

  async function markTarget() {
    if (active || pending || !checked || checked.preview.goals.length !== 1) return;
    const token = ++operation.current;
    setError('');
    setNotice('');
    setPending(true);
    try {
      await route.markTarget(checked.preview.goals[0]);
      if (operation.current === token) setNotice('targetSaved');
    } catch (err) {
      if (operation.current === token) setError(String(err));
    } finally {
      if (operation.current === token) setPending(false);
    }
  }

  async function launch() {
    if (!checked || !canLaunch) return;
    setError('');
    try {
      await route.launch(checked.preview.goals, draft.passes, draft.returnToStart, legacy);
    } catch (err) {
      setError(String(err));
    }
  }
  return {
    draft, edit, undo, hasHistory: history.length > 0, add, replaceAt, setReplaceAt,
    pending, checked, changes, rehearse, launch, markTarget, canLaunch, passesAllowed,
    legacy, setLegacy, legacyAllowed, status: !active && status?.session_id === dismissed ? undefined : status,
    sameMap, active, changing, control, stale, syncRemaining, liveStart,
    error, setError, notice, setNotice,
  };
}

export type RouteEditor = ReturnType<typeof useRouteEditor>;
