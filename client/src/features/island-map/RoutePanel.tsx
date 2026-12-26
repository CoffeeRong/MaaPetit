import { ArrowDown, ArrowUp, Crosshair, FastForward, MapPin, Navigation, Pencil, Play, Route, Shuffle, Square, Trash2, Undo2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { IslandSummary, MinimapPose } from '@/island/minimapTypes';
import type { MapState, MapTool } from './geometry';
import { cellLabel, contains } from './geometry';
import { emptyDraft, moveGoal, optimizeOrder } from './routeDraft';
import type { RouteEditor } from './useRouteEditor';

interface RouteProps {
  editor: RouteEditor;
  island: IslandSummary;
  state: MapState;
  tool: MapTool;
  setTool: (tool: MapTool) => void;
  player?: MinimapPose | null;
}

function Progress({ editor }: { editor: RouteEditor }) {
  const { t } = useTranslation();
  const { status, sameMap, active, changing, setError } = editor;
  if (!status || !(sameMap || active)) return null;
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
    {!status.legacy && sameMap && (active || status.done > 0) && <>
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

export default function RoutePanel({ island, editor, tool, state, setTool, player }: RouteProps) {
  const { t } = useTranslation();
  const { draft, edit, undo, hasHistory, replaceAt, setReplaceAt, checked, changes, pending, active, changing,
    legacy, legacyAllowed, setLegacy, canLaunch, passesAllowed, rehearse, launch, error, notice } = editor;
  const { goals, start, passes, returnToStart } = draft;
  const preview = checked?.preview;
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
      <div className="grid grid-cols-2 gap-1">
        <button aria-pressed={tool === 'origin'} onClick={() => { setTool('origin'); setReplaceAt(null); }}><Crosshair />{t('islandMap.origin')}</button>
        <button aria-pressed={tool === 'point'} onClick={() => { setTool('point'); setReplaceAt(null); }}><MapPin />{t('islandMap.addPoint')}</button>
      </div>
      <div className="my-2 flex flex-wrap items-center justify-between gap-1 text-xs text-text-muted">
        <span>{t('islandMap.previewStart')}</span>
        <span className="flex items-center gap-1 text-text-secondary">
          {start ? cellLabel(start, island) : t((checked ? !checked.simulated : editor.liveStart) ? 'islandMap.currentPos' : 'islandMap.autoOrigin')}
          {start && <button className="atlas-icon" title={t('islandMap.clear')} onClick={() => edit({ ...draft, start: null })}><X /></button>}
        </span>
        {player && contains(island, player) && <button title={t('islandMap.currentPosHint')}
          onClick={() => edit({ ...draft, start: { x: player.x, y: player.y } })}>{t('islandMap.currentPos')}</button>}
      </div>
      {replaceAt != null && <p className="text-xs text-accent">{t('islandMap.editPoint', { number: replaceAt + 1 })}</p>}
      {!goals.length && <div className="atlas-help">{t('islandMap.pickFirst')}</div>}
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
        <button title={t('islandMap.clear')} disabled={!goals.length && !start} onClick={() => edit(emptyDraft())}><Trash2 /></button>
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
      {preview && <div className="atlas-progress my-2">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-1 text-xs font-semibold">
          <span>{t('islandMap.previewBadge')}</span>
          <span>{t('islandMap.visits', { count: preview.count })}</span>
        </div>
        <dl>
          {preview.start && <><dt>{t('islandMap.actualStart')}</dt><dd>{cellLabel(preview.start, island)}</dd></>}
          <dt>{t('islandMap.distance')}</dt><dd>{preview.meters} m</dd>
          <dt>{t('islandMap.duration')}</dt><dd>{preview.seconds} s</dd>
          <dt>{t('islandMap.jumps')}</dt><dd>{preview.jumps}</dd>
        </dl>
        {adjusted && <p className="mt-2 text-xs">{t('islandMap.differentGoal')}</p>}
      </div>}
      <div className="mt-2 grid gap-1.5">
        <button disabled={editor.stale || !goals.length || pending || !island.has_grid} onClick={() => void rehearse()} title={t('islandMap.beforeMove')}>
          <Route />{t(pending ? 'islandMap.planning' : 'islandMap.preview')}
        </button>
        {island.has_scan && <button className="atlas-primary" disabled={!canLaunch} onClick={() => void launch()}>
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
        {t(!island.has_scan ? 'islandMap.terrainNotice' : changing ? 'islandMap.willRestart' : active ? 'islandMap.beforeMove' : 'islandMap.liveHint')}
      </p>
    </section>
  );
}
