import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { toast } from 'sonner';
import { Database, History, ScanLine, X } from 'lucide-react';
import { terrainAccess, type CacheAccess, type CacheDecision } from '@/services/islandCacheAccess';

import type { ScanPreview } from './useIslandCatalog';
import ScanPreviewButton from './ScanPreviewButton';

const pages = [['snapshotList', Database], ['scanOptions', ScanLine], ['scanHistory', History]] as const;

interface Settings {
  preset: 'standard' | 'dense' | 'custom';
  horizontal: number;
  vertical: number;
  settle: number;
  snapshot: string;
  adaptive: boolean;
}
interface Geometry {
  native: number[] | null;
  capture?: number[] | null;
  gesture: number[];
  native_step: number[] | null;
  squeeze: number;
  settle: number;
  preset: Settings['preset'];
}
interface Catalog {
  cacheAccess: CacheAccess;
  preview?: Geometry | null;
  unsupportedScreen?: number[] | null;
  settings: Settings;
  snapshots: { id: string; account: number; time: number; map: number; layers: number; addedCostLayer?: boolean; sameSource?: boolean }[];
  scans: { geometry?: Geometry | null; id: string; time: number; island: string; tiles: number; status: string; overlap: (number | null)[] }[];
  events: { time: number; state: string; action: string; reason: string; observations?: { elapsedMs?: Record<string, number> }[] }[];
}
const presets = { standard: [440, 215, 280], dense: [340, 160, 350] };
const bounds = { horizontal: [300, 460], vertical: [140, 220], settle: [250, 900] };
const percent = (n: number | null) => n == null ? '—' : Math.round(n * 100) + '%';
const when = (ms: number) => new Date(ms).toLocaleString();

function pixels(size: number[] | null | undefined) {
  return Array.isArray(size) && size.length === 2 && size.every(n => Number.isInteger(n) && n > 0)
    ? size.join(' × ') : '—';
}

function ScanGeometry({ plan, preview = false }: { plan: Geometry; preview?: boolean }) {
  const { t } = useTranslation();
  // A window estimate has no captured frame. History must use its own recorded sizes.
  return <>
    <p>{preview && t('islandMap.appliedScan') + ' · '}{t('islandMap.' + plan.preset)}</p>
    <p className="flex flex-wrap gap-x-4 tabular-nums">
      <span>{t('islandMap.gameWindow')} {pixels(plan.native)}</span>
      <span>{t('islandMap.captureFrame')} {preview ? t('islandMap.capturePending') : pixels(plan.capture)}</span>
    </p>
    <p className="flex flex-wrap gap-x-4 tabular-nums">
      <span>{t('islandMap.gesture')} {pixels(plan.gesture)}</span>
      <span>{t('islandMap.device')} {pixels(plan.native_step)}</span>
      {plan.squeeze > 0 && plan.squeeze !== 1 && <span>{t('islandMap.horizontalRatio')} ×{plan.squeeze}</span>}
      <span>{plan.settle} ms</span>
    </p>
  </>;
}

export default function ScanActions({ preview, openMap }: {
  preview: ScanPreview | null | undefined; openMap: (id: string) => void;
}) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<Catalog>();
  const [page, setPage] = useState<(typeof pages)[number][0]>('snapshotList');
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const [draft, setDraft] = useState<Settings | null>(null);
  const settings = draft ?? data?.settings;
  const dirty = !!draft;
  const snapshotLabel = (c: Catalog['snapshots'][number]) =>
    [t('islandMap.cacheAccount') + ' ' + c.account, c.map, when(c.time), c.layers + ' ' + t('islandMap.layers'), c.id.slice(-6)].join(' · ');
  function close() {
    if (pending) return;
    if (dirty) {
      setMessage(t('islandMap.unsavedScan'));
      return;
    }
    dialog.current?.close();
  }
  const allowed = data?.cacheAccess === 'allowed';
  const expired = allowed && settings?.snapshot && !data?.snapshots.some(c => c.id === settings.snapshot);
  const disabled = pending || !!expired || !settings || (Object.keys(bounds) as (keyof typeof bounds)[]).some(key =>
    !Number.isInteger(settings[key]) || settings[key] < bounds[key][0] || settings[key] > bounds[key][1]);
  async function request(action: 'list' | 'save' | 'register' | 'terrain' | 'bind' | CacheDecision, id?: string, next = settings) {
    if (pending) return;
    if (action === 'terrain' || action === 'bind') {
      const clearing = action === 'bind' && id === '';
      if (dirty || !allowed || (!clearing && !data.snapshots.some(c => c.id === id))) return;
    }
    setPending(true);
    setMessage('');
    try {
      if (action === 'terrain') {
        const map = await invoke<{ island: string; taskBound: boolean }>('island_scan_workspace', { request: { action, id } });
        openMap(map.island);
        dialog.current?.close();
        toast.info(t(map.taskBound ? 'islandMap.previewBound' : 'islandMap.previewUnbound'));
        return;
      }
      const changingAccess = action === 'allowed' || action === 'denied';
      if (changingAccess) {
        await terrainAccess(action);
        setData(current => current && { ...current, cacheAccess: action, snapshots: [] });
      }
      const expectedSnapshot = data?.settings.snapshot;
      if (action === 'register') {
        const copy = await invoke<{ island: string; trees: number }>('island_scan_workspace',
          { request: { action, id, settings: next } });
        openMap(copy.island);
        dialog.current?.close();
        toast.info(t('islandMap.copyReady', { name: copy.island.slice(-6), count: copy.trees }));
      } else {
        const update = action === 'bind' ? { action: 'save', snapshot: id, expectedSnapshot }
          : action === 'save' ? { action, settings: next, expectedSnapshot } : { action: 'list' };
        const catalog = await invoke<Catalog>('island_scan_workspace', { request: update });
        if (action === 'bind' && (catalog.settings.snapshot !== id ||
            id && (catalog.cacheAccess !== 'allowed' || !catalog.snapshots.some(c => c.id === id)))) {
          setMessage(t('islandMap.SnapshotChanged'));
          return;
        }
        if (action === 'save' && next && (Object.keys(next) as (keyof Settings)[]).some(key =>
          next[key] !== catalog.settings[key])) throw new Error(t('islandMap.InvalidScan'));
        setData(catalog);
        if (!changingAccess) setDraft(null);
        if (action === 'save' || action === 'bind') setMessage(t('islandMap.savedScan'));
      }
    } catch (err) {
      setMessage(t('islandMap.' + String(err), String(err)));
    } finally {
      setPending(false);
    }
  }
  function change(patch: Partial<Settings>, save = false) {
    if (!settings) return;
    const next = { ...settings, ...patch };
    setDraft(next);
    setMessage(t('islandMap.unsavedScan'));
    if (save && !expired) void request('save', undefined, next);
  }
  function preset(key: Settings['preset']) {
    if (key === 'custom') return change({ preset: key });
    const [horizontal, vertical, settle] = presets[key];
    change({ preset: key, horizontal, vertical, settle }, true);
  }
  return <>
    <button className="atlas-primary atlas-create" aria-haspopup="dialog" title={t('islandMap.cacheAndScan')} aria-label={t('islandMap.cacheAndScan')}
      onClick={() => { setData(undefined); setPage('snapshotList'); dialog.current?.showModal(); void request('list'); }}>
      <Database /><span>{t('islandMap.cacheAndScan')}</span>
    </button>
    <dialog ref={dialog} onCancel={e => { e.preventDefault(); close(); }} aria-labelledby="scan-options-title" className="atlas-scan-options">
      <header className="flex items-center gap-2">
        <h2 id="scan-options-title" className="mr-auto font-semibold">{t('islandMap.cacheAndScan')}</h2>
        <button disabled={pending || dirty} onClick={() => void request('list')}>{t('islandMap.refresh')}</button>
        <button aria-label={t('islandMap.closePreview')} disabled={pending} onClick={close}><X /></button>
      </header>
      <div role="group" className="atlas-catalog-tabs" aria-label={t('islandMap.cacheAndScan')}>
        {pages.map(([key, Icon]) => <button key={key} aria-pressed={page === key}
          disabled={pending || (dirty && key !== page)} onClick={() => { setPage(key); setMessage(''); }}>
          <Icon />{t('islandMap.' + key)}
        </button>)}
      </div>
      <p role="status" className="text-accent">{pending ? t('islandMap.working') : message}</p>
      {data && settings && <>
        {page === 'snapshotList' && <>
          <section className="grid gap-2 rounded-lg border border-border p-3" aria-labelledby="cache-access-title">
            <h3 id="cache-access-title">{t('islandMap.cacheQuestion')}</h3>
            <p>{t('islandMap.cacheNotice')}</p>
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-auto font-medium" role="status">{t('islandMap.cache_' + data.cacheAccess)}</span>
              {data.cacheAccess !== 'denied' && <button disabled={pending} onClick={() => void request('denied')}>
                {t(allowed ? 'islandMap.cacheRevoke' : 'islandMap.cacheDeny')}
              </button>}
              {!allowed && <button disabled={pending} onClick={() => void request('allowed')}>{t('islandMap.cacheAllow')}</button>}
            </div>
          </section>
          <section className="grid gap-2" aria-labelledby="terrain-title">
            <h3 id="terrain-title">{t('islandMap.buildTerrain')}</h3>
            <p>{t('islandMap.terrainHelp')}</p>
            {allowed && <div className="flex flex-wrap items-center gap-2 rounded-lg bg-accent/10 p-2" role="status">
              <span className="min-w-0 flex-1 font-medium">
                {!settings.snapshot ? t('islandMap.noTaskSnapshot') :
                  expired ? t('islandMap.SnapshotChanged') : t('islandMap.taskSnapshot') + ' · ' + settings.snapshot.slice(-6)}
              </span>
              {settings.snapshot && <button disabled={pending || dirty} onClick={() => void request('bind', '')}>
                {t('islandMap.clearTaskSnapshot')}
              </button>}
            </div>}
            {allowed && <p>{t(data.snapshots.length ? 'islandMap.snapshotHint' : 'islandMap.TerrainUnavailable')}</p>}
            {allowed && <div className="grid max-h-56 gap-2 overflow-auto">
              {data.snapshots.map(c => <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border p-2" key={c.id}>
                <span className="min-w-40 flex-1">{snapshotLabel(c)}
                  {expired && (c.addedCostLayer || c.sameSource) && <span className="mt-1 block text-xs text-muted-foreground">
                    {t(c.addedCostLayer ? 'islandMap.addedCostLayer' : 'islandMap.sameSource')}
                  </span>}
                </span>
                <button disabled={pending || dirty} onClick={() => void request('terrain', c.id)}>
                  {t('islandMap.buildTerrain')}
                </button>
                <button className="atlas-primary" disabled={pending || dirty || c.id === settings.snapshot}
                  onClick={() => void request('bind', c.id)}>
                  {t(c.id === settings.snapshot ? 'islandMap.taskSnapshot' : 'islandMap.useForTasks')}
                </button>
              </div>)}
            </div>}
          </section>
        </>}
        {page === 'scanOptions' && <>
          <h3>{t('islandMap.optionalScan')}</h3>
          <p className="atlas-note">{t('islandMap.visualHelp')}</p>
          <p>{t('islandMap.scanModeCopy')}</p>
          {data.unsupportedScreen ? <div className="rounded-lg border border-red-500/50 bg-red-500/5 p-2" role="alert">
            <strong>{t('islandMap.gameWindow')} {pixels(data.unsupportedScreen)}</strong>
            <div>{t('islandMap.MapResolutionUnsupported')}</div>
          </div> : data.preview ? <ScanGeometry plan={data.preview} preview />
            : <p>{t('islandMap.readAtScan')} · {t('islandMap.' + data.settings.preset)}</p>}
          <fieldset disabled={pending} className="grid gap-2">
            <div className="flex flex-wrap gap-1">
              {(['standard', 'dense', 'custom'] as const).map(key =>
                <button key={key} aria-pressed={settings.preset === key} onClick={() => preset(key)}>{t('islandMap.' + key)}</button>)}
            </div>
            <label className="flex gap-2 items-center">
              <input type="checkbox" disabled={settings.preset === 'custom'}
                checked={settings.preset !== 'custom' && settings.adaptive}
                onChange={e => change({ adaptive: e.target.checked }, true)} />
              {t('islandMap.adaptiveScan')}
            </label>
            <div className="grid grid-cols-3 gap-2">
              {(Object.keys(bounds) as (keyof typeof bounds)[]).map(key => <label key={key} className="min-w-0">
                {t('islandMap.' + key)}
                <input className="w-full" type="number" min={bounds[key][0]} max={bounds[key][1]}
                  value={settings[key] || ''} disabled={settings.preset !== 'custom'}
                  onChange={e => change({ [key]: Number(e.target.value) })} />
                <small>{bounds[key].join(' – ')}</small>
              </label>)}
            </div>
            <p>{t('islandMap.stepHint')} {percent(1 - settings.horizontal / 1120)} × {percent(1 - settings.vertical / 398)}</p>
            {allowed && <label>{t('islandMap.snapshot')}
              <select className="w-full" value={settings.snapshot} onChange={e => change({ snapshot: e.target.value })}>
                <option value="">{t('islandMap.visual')}</option>
                {expired && <option value={settings.snapshot} disabled>{t('islandMap.SnapshotChanged')}</option>}
                {data.snapshots.map(c => <option key={c.id} value={c.id}>{snapshotLabel(c)}</option>)}
              </select>
            </label>}
            {allowed && settings.snapshot && <p role="status">{t('islandMap.snapshotHint')}</p>}
            {dirty && <button onClick={() => { setDraft(null); setMessage(''); }}>{t('islandMap.discardScan')}</button>}
            <button className="atlas-primary" disabled={disabled} onClick={() => void request('save')}>{t('islandMap.saveScan')}</button>
          </fieldset>
        </>}
        {page === 'scanHistory' && <>
          <h3>{t('islandMap.scanHistory')}</h3>
          <p>{t(allowed ? 'islandMap.copyHint' : 'islandMap.CacheAccessRequired')}</p>
          {data.scans.map(scan => <article className="flex flex-wrap items-center gap-2" key={scan.id}>
            <div className="flex-1">{scan.island.slice(-6)} · {when(scan.time)} · {t('islandMap.' + scan.status, scan.status)}
              {scan.geometry && <ScanGeometry plan={scan.geometry} />}
              <p>{t('islandMap.actualOverlap', { count: scan.tiles })} {scan.overlap.map(percent).join(' × ')}</p></div>
            <button disabled={!allowed || disabled || dirty || !settings.snapshot}
              onClick={() => void request('register', scan.id)}>{t('islandMap.realign')}</button>
          </article>)}
          {!!data.events.length && <h3>{t('islandMap.fixHistory')}</h3>}
          {data.events.slice(0, 12).map((ev, i) => <details key={ev.time + '-' + i}>
            <summary>{when(ev.time)} · {t(ev.action === 'locate' ? 'islandMap.locateShort' : 'islandMap.begin')} · {t('islandMap.' + (ev.reason || ev.state), ev.reason || ev.state)}</summary>
            {ev.observations?.map((o, k) => <p key={k}>{Object.entries(o.elapsedMs ?? {}).map(([stage, ms]) =>
              t('islandMap.stage_' + stage, stage) + ' ' + ms + ' ms').join(' · ')}</p>)}
          </details>)}
        </>}
      </>}
    </dialog>
    {preview && <ScanPreviewButton key={preview.revision} preview={preview} />}
  </>;
}
