import { ArrowDown, ArrowUp, Crosshair, FastForward, MapPin, Navigation, Pencil, Play, Route, Shuffle, Square, Trash2, Undo2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { IslandSummary } from '@/island/minimapTypes';
import type { MapState, MapTool } from './geometry';
import { cellLabel } from './geometry';
import { emptyDraft, moveGoal, optimizeOrder } from './routeDraft';
import type { RouteEditor } from './useRouteEditor';

interface RouteProps {
  editor: RouteEditor;
  island: IslandSummary;
  state: MapState;
  tool: MapTool;
  setTool: (tool: MapTool) => void;
}

function Progress({ editor }: { editor: RouteEditor }) {
  const { t } = useTranslation();
  const { status, sameMap, active, changing, setError } = editor;
  if (!status || status.state === 'located' || !(sameMap || active)) return null;
  const dispatch = (action: 'skip' | 'stop') => {
    void editor.control(action).catch((err) => setError(String(err)));
  };
  return <div className="atlas-progress mb-3" role="status">
    <div className="flex flex-wrap items-center justify-between gap-1">
      <strong>{t(sameMap ? 'islandMap.' + status.state : 'islandMap.otherIsland')}</strong>
      {active && <button className="atlas-stop" disabled={status.state === 'stopping'}
        onClick={() => dispatch('stop')}><Square />{t('islandMap.stop')}</button>}
    </div>
    {status.reason && <p className="mt-1 break-words">{t('islandMap.' + status.reason, status.reason)}</p>}
    {!status.legacy && !status.locate_only && sameMap && (active || status.done > 0) && <>
      <div className="my-1 flex flex-wrap gap-x-2 text-xs">
        <span>{t('islandMap.done', { count: status.done })}</span>
        <span>{t('islandMap.remaining', { count: status.remaining })}</span>
        {status.skipped > 0 && <span>{t('islandMap.skipped', { count: status.skipped })}</span>}
      </div>
      {changing && <div className="mt-2 flex flex-wrap gap-1">
        {status.remaining > 1 && <button onClick={() => dispatch('skip')}><FastForward />{t('islandMap.skip')}</button>}
        <button onClick={editor.syncRemaining}>{t('islandMap.syncRemaining')}</button>
      </div>}
      {editor.stale && <p className="mt-1 text-xs" role="alert">{t('islandMap.progressChanged')}</p>}
    </>}
  </div>;
}

export default function RoutePanel({ island, editor, tool, state, setTool }: RouteProps) {
  const { t } = useTranslation();
  const { draft, edit, undo, hasHistory, replaceAt, setReplaceAt, changes, pending, active, changing,
    legacy, legacyAllowed, setLegacy, canLaunch, passesAllowed, rehearse, launch, error, notice } = editor;
  const { goals, start, passes, returnToStart } = draft;
  const preview = editor.plan;
  const locate = editor.needsLocation && island.has_scan && !active;
  const retry = locate && editor.sameMap && editor.status?.state === 'failed' && editor.status.locate_only;
  const usePlayer = () => { setTool('point'); edit({ ...draft, start: null }); };
  const adjusted = changes.some(Boolean);
  const remove = (index: number) => edit({ ...draft, goals: goals.filter((_, i) => i !== index) });
  const move = (index: number, delta: number) => edit({ ...draft, goals: moveGoal(goals, index, delta) });
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-1">
        <h2><Navigation />{t('islandMap.route')}</h2>
        <span className="atlas-state">{t('islandMap.' + state)}</span>
      </div>
      <Progress editor={editor} />
      <button className="w-full" aria-pressed={tool === 'point'} onClick={() => { setTool('point'); setReplaceAt(null); }}>
        <MapPin />{t('islandMap.addPoint')}
      </button>
      <div className="my-2 flex flex-wrap items-center justify-between gap-1 text-xs text-text-muted">
        <span>{t('islandMap.previewStart')}</span>
        <span className="flex items-center gap-1 text-text-secondary">
          {start ? t('islandMap.simulate') + ' · ' + cellLabel(start, island)
            : editor.liveStart ? t('islandMap.currentPos') + ' · ' + cellLabel(editor.liveStart, island)
              : t(island.has_scan ? 'islandMap.autoOrigin' : 'islandMap.origin')}
        </span>
      </div>
      {island.has_scan && !start && !active && !legacy && <div className="mb-2 text-xs">
        <div className="flex items-center gap-1">
          <button className="flex-1" aria-pressed={tool === 'searchHint'} onClick={() => {
            setReplaceAt(null);
            setTool(tool === 'searchHint' ? 'point' : 'searchHint');
          }}>
            <Crosshair />{t('islandMap.searchHint')}
            {editor.searchHint && <span> · {cellLabel(editor.searchHint, island)}</span>}
          </button>
          {editor.searchHint && <button aria-label={t('islandMap.clearSearch')} title={t('islandMap.clearSearch')}
            onClick={() => { editor.setSearchHint(null); setTool('point'); }}><X /></button>}
        </div>
        {(editor.searchHint || tool === 'searchHint') && <p className="my-1 text-text-muted">
          {t('islandMap.searchHelp')}
        </p>}
      </div>}
      <details open={!island.has_scan} className="my-2 text-xs text-text-secondary" onToggle={(e) => {
        if (!e.currentTarget.open && tool === 'origin') setTool('point');
      }}>
        <summary className="cursor-pointer">{t(island.has_scan ? 'islandMap.advancedPreview' : 'islandMap.previewStart')}</summary>
        {island.has_scan && <p className="my-1 text-text-muted">{t('islandMap.manualHint')}</p>}
        <button aria-pressed={tool === 'origin'} onClick={() => { setTool('origin'); setReplaceAt(null); }}>
          <Crosshair />{t('islandMap.origin')}
        </button>
      </details>
      {replaceAt != null && <p className="text-xs text-accent">{t('islandMap.editPoint', { number: replaceAt + 1 })}</p>}
      {!goals.length && <div className="atlas-help">{t(island.has_scan ? 'islandMap.pickFirst'
        : start ? 'islandMap.addPoint' : 'islandMap.origin')}</div>}
      <ol className="atlas-stops" aria-label={t('islandMap.waypoints')}>
        {goals.map((point, i) => (
          <li key={i} className="flex items-center gap-1">
            <span className="atlas-number">{i + 1}</span>
            <span className="min-w-0 flex-1 text-xs tabular-nums">
              {cellLabel(point, island)}
              {changes[i] && preview && <span className="block font-semibold text-amber-600">→ {cellLabel(preview.goals[i], island)}</span>}
            </span>
            <button className="atlas-icon" aria-pressed={replaceAt === i} title={t('islandMap.change')}
              onClick={() => { setTool('point'); setReplaceAt(replaceAt === i ? null : i); }}><Pencil /></button>
            <button className="atlas-icon" title={t('islandMap.moveUp')} disabled={!i} onClick={() => move(i, -1)}><ArrowUp /></button>
            <button className="atlas-icon" title={t('islandMap.moveDown')} disabled={i === goals.length - 1} onClick={() => move(i, 1)}><ArrowDown /></button>
            <button className="atlas-icon" title={t('islandMap.remove')} onClick={() => remove(i)}><X /></button>
          </li>
        ))}
      </ol>
      <div className="my-2 flex flex-wrap gap-1">
        <button title={t('islandMap.optimizeHint')} disabled={goals.length < 2}
          onClick={() => edit(optimizeOrder(draft))}><Shuffle />{t('islandMap.optimize')}</button>
        <button title={t('islandMap.undo')} disabled={!hasHistory} onClick={undo}><Undo2 /></button>
        <button title={t('islandMap.clear')} disabled={!goals.length && !start}
          onClick={() => { editor.setSearchHint(null); setTool(island.has_scan ? 'point' : 'origin'); edit({ ...emptyDraft(), preferStairs: draft.preferStairs }); }}><Trash2 /></button>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
        <label className="flex items-center gap-1">{t('islandMap.passes')}
          <select value={passes} onChange={(ev) => edit({ ...draft, passes: Number(ev.target.value) })}>
            {Array.from({ length: passesAllowed }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={returnToStart} onChange={() => edit({ ...draft, returnToStart: !returnToStart })} />
          {t('islandMap.returnToStart')}
        </label>
      </div>
      {!legacy && <div className="mt-2 text-xs">
        <label className="flex items-center gap-1" title={t('islandMap.stairsHint')}>
          <input type="checkbox" checked={draft.preferStairs}
            onChange={(event) => edit({ ...draft, preferStairs: event.target.checked })} />
          {t('islandMap.preferStairs')}
        </label>
        {!draft.preferStairs && <p className="mt-1 text-text-secondary">{t('islandMap.stairsHint')}</p>}
      </div>}
      {preview?.start && <div className="atlas-progress my-2">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-xs font-semibold">
          <span>{t(start ? 'islandMap.simulate' : 'islandMap.playerPreview')}</span>
          <span>{t('islandMap.visits', { count: preview.count })}</span>
        </div>
        <dl>
          {preview.start && <><dt>{t('islandMap.actualStart')}</dt><dd>{cellLabel(preview.start, island)}</dd></>}
          <dt>{t('islandMap.distance')}</dt><dd>{preview.meters} m</dd>
          <dt>{t('islandMap.modelTime')}</dt><dd>{preview.seconds} s</dd>
          {preview.checks != null && <><dt>{t('islandMap.checkTime', { count: preview.checks })}</dt><dd>≈ {preview.checkSeconds} s</dd></>}
          <dt>{t('islandMap.jumps')}</dt><dd>{preview.jumps}</dd>
        </dl>
        {preview.startWarning === 'UnsafeEndpoint' &&
          <p role="status" className="mt-2 text-sm text-amber-700 dark:text-amber-300">{t('islandMap.startClearance')}</p>}
        {adjusted && <p className="mt-2 text-xs">{t('islandMap.differentGoal')}</p>}
      </div>}
      <div className="mt-2 grid gap-1.5">
        {(!editor.needsLocation || locate || !preview) && <button className={locate ? 'atlas-primary' : ''}
          disabled={editor.stale || !goals.length || pending || !island.has_grid || (!island.has_scan && !start) || (active && !changing)}
          onClick={() => void rehearse()} title={t(locate ? 'islandMap.locateHelp' : 'islandMap.beforeMove')}>
          <Route />{t(pending ? 'islandMap.planning' : retry ? 'islandMap.retryFix' : locate && preview ? 'islandMap.locatePreview' : 'islandMap.preview')}
        </button>}
        {island.has_scan && start && <button onClick={usePlayer}>{t('islandMap.usePlayer')}</button>}
        {island.has_scan && !start && !locate && <button className="atlas-primary" disabled={!canLaunch} onClick={() => void launch()}>
          <Play />{t(changing ? 'islandMap.replace' : adjusted ? 'islandMap.confirmLanding' : 'islandMap.begin')}
        </button>}
        {island.has_scan && goals.length === 1 && !active && <button disabled={pending || !preview}
          title={t('islandMap.markHelp')} onClick={() => void editor.markTarget()}>
          {t('islandMap.setTarget')}{preview && ' · ' + cellLabel(preview.goals[0], island)}
        </button>}
        {legacyAllowed && island.has_scan && <label className="flex items-center gap-1 text-xs text-text-secondary" title={t('islandMap.legacyHint')}>
          <input type="checkbox" checked={legacy} onChange={() => setLegacy(!legacy)} />{t('islandMap.legacy')}
        </label>}
      </div>
      {error && <p className="mt-2 break-words text-xs text-red-500" role="alert">{t('islandMap.' + error, error)}</p>}
      {notice && <p className="mt-2 text-xs" role="status">{t('islandMap.' + notice)}
        {notice === 'targetSaved' && preview && ' · ' + cellLabel(preview.goals[0], island)}</p>}
      <p className="mt-2 text-xs text-text-muted">
        {t(!island.has_scan ? 'islandMap.terrainNotice' : changing ? 'islandMap.willRestart'
          : locate || editor.status?.locate_only && active ? 'islandMap.locateHelp' : 'islandMap.liveHint')}
      </p>
    </section>
  );
}
