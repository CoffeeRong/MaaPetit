import { useEffect, useRef, useState } from 'react';
import type { IslandSummary, MinimapSnapshot } from '@/island/minimapTypes';
import { pointShifted, useIslandRoute } from '@/island/islandRoute';
import type { Point } from './geometry';
import { useRouteReview } from '@/island/useRouteReview';
import { emptyDraft, MAX_POINTS, type Draft } from './routeDraft';

export function useRouteEditor(island: IslandSummary, edits: number, hasBlocks: boolean, snapshot: MinimapSnapshot | null, devMode = false) {
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  // A search hint belongs to this map session. Never export it with a route
  // or let the preview use it as an observed player position.
  const [hint, setHint] = useState<{ point: Point; since: number }>();
  const [history, setHistory] = useState<Draft[]>([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [legacy, setLegacy] = useState(false);
  const [replaceAt, setReplaceAt] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const operation = useRef(0);
  const route = useIslandRoute(island, edits);
  const { status, active, sameMap, changing, control } = route;
  const following = useRef<{ original: Draft; session: string; seq: number; cursor: number; dirty: boolean } | undefined>(undefined);
  const [stale, setStale] = useState(false);
  const [dismissed, setDismissed] = useState('');
  const currentHint = !active && !legacy && !draft.start ? hint : undefined;
  const searchHint = currentHint?.point;
  const review = useRouteReview(island, edits,
    currentHint && snapshot && snapshot.updated_at_ms <= currentHint.since ? null : snapshot,
    currentHint && status?.state === 'located' && (status.observed_at_ms ?? 0) <= currentHint.since ? undefined : status,
    stale ? null : draft);
  const { plan, player: liveStart, needsLocation } = review;
  const pending = saving || review.pending;
  const legacyAllowed = devMode && !active && !hasBlocks && draft.goals.length === 1 && draft.passes === 1
    && !draft.returnToStart && draft.preferStairs;
  const canLaunch = island.has_scan && !!plan?.start && !draft.start && !pending && (changing || !active)
    && (!legacy || legacyAllowed);
  const passesAllowed = Math.min(20, Math.floor(256 / Math.max(1, draft.goals.length)));
  const changes = plan?.goals.map((goal, i) => pointShifted(goal, draft.goals[i], island.tile_px)) ?? [];

  const invalidate = () => {
    operation.current++;
    setSaving(false);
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
    setDraft({ ...emptyDraft(), preferStairs: status.prefer_stairs ?? true,
      goals: remaining.length <= MAX_POINTS ? remaining : [] });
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
    if (next.start) setHint(undefined);
    setDraft(next);
  }
  function setSearchHint(point: Point | null) {
    if (active) return;
    invalidate();
    setHint(point ? { point: { x: point.x, y: point.y }, since: Date.now() } : undefined);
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
    if (!draft.goals.length || pending || stale) return;
    setError('');
    setNotice('');
    if (!needsLocation || !island.has_scan || active || !plan) {
      review.refresh();
      return;
    }
    try {
      await route.locate(plan.goals, searchHint);
    } catch (err) {
      setError(String(err));
    }
  }

  async function markTarget() {
    if (active || pending || !plan || plan.goals.length !== 1) return;
    const token = ++operation.current;
    setError('');
    setNotice('');
    setSaving(true);
    try {
      await route.markTarget(plan.goals[0], draft.preferStairs);
      if (operation.current === token) setNotice('targetSaved');
    } catch (err) {
      if (operation.current === token) setError(String(err));
    } finally {
      if (operation.current === token) setSaving(false);
    }
  }

  async function launch() {
    if (!plan || !canLaunch) return;
    setError('');
    try {
      await route.launch(plan.goals, draft, legacy, searchHint);
      setHint(undefined);
    } catch (err) {
      setError(String(err));
    }
  }
  return {
    draft, edit, undo, searchHint, setSearchHint, hasHistory: history.length > 0, add, replaceAt, setReplaceAt,
    pending, plan, changes, rehearse, launch, markTarget, canLaunch, passesAllowed, needsLocation,
    legacy, setLegacy, legacyAllowed, status: !active && status?.session_id === dismissed ? undefined : status,
    sameMap, active, changing, control, stale, syncRemaining, liveStart,
    error: error || review.error, setError, notice, setNotice,
  };
}

export type RouteEditor = ReturnType<typeof useRouteEditor>;
