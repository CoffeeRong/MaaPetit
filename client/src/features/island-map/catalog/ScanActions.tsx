import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { SlidersHorizontal, X } from 'lucide-react';

import type { ScanPreview } from './useIslandCatalog';
import ScanPreviewButton from './ScanPreviewButton';

interface Settings {
  preset: 'standard' | 'dense' | 'custom';
  horizontal: number;
  vertical: number;
  settle: number;
  snapshot: string;
}
interface Catalog {
  settings: Settings;
  snapshots: { id: string; time: number; map: number; layers: number }[];
  scans: { id: string; time: number; island: string; tiles: number; status: string; overlap: (number | null)[] }[];
  events: { time: number; state: string; action: string; reason: string; observations?: { elapsedMs?: Record<string, number> }[] }[];
}
const presets = { standard: [440, 215, 280], dense: [340, 160, 350] };
const bounds = { horizontal: [300, 460], vertical: [140, 220], settle: [250, 900] };
const percent = (n: number | null) => n == null ? '—' : Math.round(n * 100) + '%';
const when = (ms: number) => new Date(ms).toLocaleString();

export default function ScanActions({ preview, refresh }: { preview: ScanPreview | null | undefined; refresh: () => void }) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<Catalog>();
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const settings = data?.settings;
  const expired = settings?.snapshot && !data?.snapshots.some(c => c.id === settings.snapshot);
  const disabled = pending || !!expired || !settings || (Object.keys(bounds) as (keyof typeof bounds)[]).some(key =>
    !Number.isInteger(settings[key]) || settings[key] < bounds[key][0] || settings[key] > bounds[key][1]);
  async function request(action: 'list' | 'save' | 'register', id?: string) {
    if (pending) return;
    setPending(true);
    setMessage('');
    try {
      const args = { request: { action, settings, id } };
      if (action === 'register') {
        const copy = await invoke<{ island: string; trees: number }>('island_scan_workspace', args);
        setMessage(t('islandMap.copyReady', { name: copy.island.slice(-6), count: copy.trees }));
        refresh();
      } else {
        setData(await invoke<Catalog>('island_scan_workspace', args));
        if (action === 'save') setMessage(t('islandMap.savedScan'));
      }
    } catch (err) {
      setMessage(t('islandMap.' + String(err), String(err)));
    } finally {
      setPending(false);
    }
  }
  function change(patch: Partial<Settings>) {
    if (data) setData({ ...data, settings: { ...data.settings, ...patch } });
    setMessage('');
  }
  function preset(key: Settings['preset']) {
    if (key === 'custom') return change({ preset: key });
    const [horizontal, vertical, settle] = presets[key];
    change({ preset: key, horizontal, vertical, settle });
  }
  return <>
    <button aria-haspopup="dialog" title={t('islandMap.scanOptions')} aria-label={t('islandMap.scanOptions')}
      onClick={() => { dialog.current?.showModal(); void request('list'); }}>
      <SlidersHorizontal /><span className="max-lg:hidden">{t('islandMap.scanOptions')}</span>
    </button>
    <dialog ref={dialog} aria-labelledby="scan-options-title" className="atlas-scan-options">
      <header className="flex items-center gap-2">
        <h2 id="scan-options-title" className="mr-auto font-semibold">{t('islandMap.scanOptions')}</h2>
        <button disabled={pending} onClick={() => void request('list')}>{t('islandMap.refresh')}</button>
        <button aria-label={t('islandMap.closePreview')} onClick={() => dialog.current?.close()}><X /></button>
      </header>
      <p role="status" className="text-accent">{pending ? t('islandMap.working') : message}</p>
      {data && settings && <>
        <fieldset disabled={pending} className="grid gap-2">
          <div className="flex flex-wrap gap-1">
            {(['standard', 'dense', 'custom'] as const).map(key =>
              <button key={key} aria-pressed={settings.preset === key} onClick={() => preset(key)}>{t('islandMap.' + key)}</button>)}
          </div>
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
          <label>{t('islandMap.snapshot')}
            <select className="w-full" value={settings.snapshot} onChange={e => change({ snapshot: e.target.value })}>
              <option value="">{t('islandMap.autoCache')}</option>
              {expired && <option value={settings.snapshot} disabled>{t('islandMap.SnapshotChanged')}</option>}
              {data.snapshots.map(c => <option key={c.id} value={c.id}>{c.map} · {when(c.time)} · {c.layers} {t('islandMap.layers')} · {c.id.slice(-6)}</option>)}
            </select>
          </label>
          <button className="atlas-primary" disabled={disabled} onClick={() => void request('save')}>{t('islandMap.saveScan')}</button>
        </fieldset>
        <h3>{t('islandMap.scanHistory')}</h3>
        <p>{t('islandMap.copyHint')}</p>
        {data.scans.map(scan => <article className="flex flex-wrap items-center gap-2" key={scan.id}>
          <div className="flex-1">{scan.island.slice(-6)} · {when(scan.time)} · {t('islandMap.' + scan.status, scan.status)}
            <p>{t('islandMap.actualOverlap', { count: scan.tiles })} {scan.overlap.map(percent).join(' × ')}</p></div>
          <button disabled={disabled} onClick={() => void request('register', scan.id)}>{t('islandMap.realign')}</button>
        </article>)}
        {!!data.events.length && <h3>{t('islandMap.fixHistory')}</h3>}
        {data.events.slice(0, 12).map((ev, i) => <details key={ev.time + '-' + i}>
          <summary>{when(ev.time)} · {t(ev.action === 'locate' ? 'islandMap.locateShort' : 'islandMap.begin')} · {t('islandMap.' + (ev.reason || ev.state), ev.reason || ev.state)}</summary>
          {ev.observations?.map((o, k) => <p key={k}>{Object.entries(o.elapsedMs ?? {}).map(([stage, ms]) =>
            t('islandMap.stage_' + stage, stage) + ' ' + ms + ' ms').join(' · ')}</p>)}
        </details>)}
      </>}
    </dialog>
    {preview && <ScanPreviewButton key={preview.revision} preview={preview} />}
  </>;
}
