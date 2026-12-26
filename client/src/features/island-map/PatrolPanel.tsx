import { useTranslation } from 'react-i18next';
import { Check, Eye, MapPinned, Save, Scan, Trees } from 'lucide-react';
import type { IslandSummary } from '@/island/minimapTypes';
import { cellLabel, type MapTool } from './geometry';
import { siteState, siteColor } from './patrol';
import type { usePatrol } from './usePatrol';

interface Props {
  island: IslandSummary;
  patrol: ReturnType<typeof usePatrol>;
  tool: MapTool;
  setTool: (tool: MapTool) => void;
  onTasks: () => void;
}

export default function PatrolPanel({ island, patrol, tool, setTool, onTasks }: Props) {
  const { t } = useTranslation();
  const { selection, plan, sites, approved, saved, busy, edit, error, receipt } = patrol;
  if (!selection) return <p role="status">{t('islandMap.loading')}</p>;
  const selected = sites.find(s => s.id === patrol.focused);
  const details = selected && receipt?.records[selected.id];
  const limit = selection.limit;
  const queued = sites.filter(s => s.order).length;
  const ordered = [...sites].sort((a, b) => (a.order ?? Infinity) - (b.order ?? Infinity));
  const message = (code: string) => code ? t('islandMap.' + code, { defaultValue: code }) : '';
  const other = saved && 'other' in saved;
  return <>
    <section className="grid gap-2">
      <h2><Trees />{t('islandMap.logging')}</h2>
      <fieldset className="grid min-w-0 gap-2" disabled={busy}>
        <div className="atlas-group">
          {(['plain', 'fruit', 'all'] as const).map(species =>
            <button key={species} className="flex-1" aria-pressed={selection.species === species}
              onClick={() => edit({ species })}>{t('islandMap.' + species)}</button>)}
        </div>
        <div className="flex gap-1">
          <button className="flex-1" aria-pressed={tool === 'area'}
            onClick={() => setTool(tool === 'area' ? 'point' : 'area')}><Scan />{t('islandMap.area')}</button>
          {selection.area && <button onClick={() => { edit({ area: null }); setTool('point'); }}>{t('islandMap.fullMap')}</button>}
        </div>
        <label className="flex items-center justify-between gap-1 text-xs">{t('islandMap.siteLimit')}
          <input className="w-[72px]" type="number" min={0} max={1000} step={1} value={limit}
            onChange={e => edit({ limit: Math.min(1000, Math.max(0, Math.floor(Number(e.target.value)))) })} />
        </label>
        <label className="flex items-center gap-1 text-xs">
          <input type="checkbox" checked={selection.auto_eat} onChange={e => edit({ auto_eat: e.target.checked })} />
          {t('islandMap.patrolEat')}
        </label>
      </fieldset>
      <div className="grid grid-cols-2 gap-1">
        <button className={plan ? '' : 'atlas-primary'} disabled={busy || !island.has_grid}
          onClick={() => void patrol.rehearse()}><Eye />{t(busy ? 'islandMap.planning' : 'islandMap.preview')}</button>
        <button className={plan && !approved ? 'atlas-primary' : ''} disabled={busy || !queued || approved || !island.has_scan}
          onClick={() => void patrol.save()}>{approved ? <Check /> : <Save />}{t(approved ? 'islandMap.savedPlan' : 'islandMap.savePlan')}</button>
      </div>
      <div role="status" className="text-xs">
        {error && <p className="text-red-500">{message(error)}</p>}
        {!island.has_scan && <p>{t('islandMap.ScanRequired')}</p>}
        {other && <p>{t('islandMap.otherPatrol')}</p>}
        {saved && !other && !approved && !busy && <p>{t('islandMap.previousPlan')}</p>}
        {plan && !queued && <p>{t('islandMap.noStations')}</p>}
        {plan && queued > 0 && <p>{t('islandMap.siteSummary', { n: queued, m: plan.meters })}</p>}
      </div>
      <div className="atlas-help">
        {t(approved ? 'islandMap.patrolReady' : 'islandMap.patrolHelp', { task: t('islandMap.logging') })}
        {approved && <button className="mt-2 w-full" onClick={onTasks}><MapPinned />{t('islandMap.chooseTask')}</button>}
      </div>
    </section>
    {sites.length > 0 && <section>
      <h2 className="mb-2">{t('islandMap.sites')}<span className="atlas-state">{sites.length}</span></h2>
      {receipt && <div className="atlas-progress mb-2 text-xs" role="status">
        {t('islandMap.patrol_' + receipt.state)} · {receipt.done}/{queued} · {Math.round(receipt.elapsedMs / 1000)} s
        {receipt.reason && <p>{message(receipt.reason)}</p>}
      </div>}
      {selected && <div className="atlas-help mb-2">
        <p className="break-all font-semibold">{selected.id} · {cellLabel(selected, island)}</p>
        {selected.stand && <p>{t('islandMap.stand')} {cellLabel(selected.stand, island)} · {Math.round(selected.heading)}°</p>}
        {selected.locked && <p>{t('islandMap.inherited')}</p>}
        {details && <p>{t('islandMap.swings', { n: details.swings })} · {t(details.picked ? 'islandMap.picked' : 'islandMap.noPickup')}
          {' · '}{(details.elapsedMs / 1000).toFixed(1)} s {message(details.reason)}</p>}
        {!selected.locked && <button className="mt-1" disabled={busy} onClick={() => patrol.toggle(selected)}>
          {t(selection.excluded.includes(selected.id) ? 'islandMap.include' : 'islandMap.exclude')}</button>}
      </div>}
      {plan && <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1 text-xs">
        {(['pending', 'excluded', 'unreachable', 'deferred', 'done', 'skipped', 'failed'] as const).map(state => {
          const count = sites.filter(s => siteState(s, receipt) === state).length;
          return count > 0 && <span key={state} className="inline-flex items-center gap-1">
            <span className="size-2 rounded-full" style={{ backgroundColor: siteColor[state] }} />
            {t('islandMap.site_' + state)} {count}
          </span>;
        })}
      </div>}
      <ul className="atlas-stops">{ordered.map(site => {
        const state = siteState(site, receipt);
        return <li key={site.id} className="flex items-center gap-1">
          <input type="checkbox" aria-label={site.id} disabled={site.locked || busy}
            checked={site.state !== 'excluded'} onChange={() => patrol.toggle(site)} />
          <button className="min-w-0 flex-1" aria-pressed={selected === site} onClick={() => patrol.focus(site.id)}>
            <span className="atlas-number" style={{ background: siteColor[state] }}>{site.order ?? '·'}</span>
            <span className="min-w-0 flex-1 truncate text-left" title={site.id}>{cellLabel(site, island)}</span>
            <span>{t('islandMap.site_' + state)}</span>
          </button>
        </li>;
      })}</ul>
    </section>}
  </>;
}
