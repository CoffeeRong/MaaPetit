import { useEffect, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { History, Pause, Play, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { IslandSummary } from '@/island/minimapTypes';
import { replayColors, validReplay, type ReplayData, type ReplayFrame } from './replay';

interface RecordInfo {
  id: string; mode: string; started: string; outcome: string; reason: string | null;
  turns?: number | null; mapMs?: number | null;
  elapsedMs: number; errorCells: number | null; opens: number; collisions: number; replans: number; done: number;
}

function seconds(ms: number) {
  return (ms / 1000).toFixed(1) + ' s';
}

export default function ReplayPanel({ island, onFrame }: {
  island: IslandSummary; onFrame: (frame?: ReplayFrame) => void;
}) {
  const { t } = useTranslation();
  const [records, setRecords] = useState<RecordInfo[]>();
  const [selected, setSelected] = useState('');
  const [epoch, refresh] = useState(0);
  const [failed, setFailed] = useState(false);
  const [data, setData] = useState<ReplayData>();
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const current = records?.find((r) => r.id === selected);
  const islandId = island.island_id, mapRevision = island.map_revision;

  useEffect(() => {
    let active = true;
    setRecords(undefined);
    setFailed(false);
    setSelected('');
    void invoke<RecordInfo[]>('island_navigation_history', { islandId, mapRevision, runId: null })
      .then((rows) => {
        if (!active) return;
        setRecords(rows);
        setSelected(rows[0]?.id ?? '');
      }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [islandId, mapRevision, epoch]);

  useEffect(() => {
    let active = true;
    setPlaying(false);
    setData(undefined);
    onFrame();
    if (!selected) return;
    setFailed(false);
    void invoke<ReplayData>('island_navigation_history', { islandId, mapRevision, runId: selected })
      .then((next) => {
        if (!active) return;
        if (!validReplay(next)) throw new Error('ReplayUnavailable');
        setData(next);
        setCursor(next.elapsedMs);
      }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [selected, islandId, mapRevision, onFrame]);

  useEffect(() => {
    if (data) onFrame({ data, cursor });
  }, [data, cursor, onFrame]);

  useEffect(() => {
    if (!data || !playing) return;
    let previous = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const step = (now - previous) * speed;
      previous = now;
      setCursor((time) => Math.min(data.elapsedMs, time + step));
    }, 60);
    return () => window.clearInterval(timer);
  }, [playing, speed, data]);

  useEffect(() => {
    if (data && cursor >= data.elapsedMs) setPlaying(false);
  }, [data, cursor]);

  return <>
    <section className="grid gap-3">
      <div className="flex items-center justify-between">
        <h2><History />{t('islandMap.replay')}</h2>
        <button title={t('islandMap.refresh')} onClick={() => refresh((n) => n + 1)}><RefreshCw /></button>
      </div>
      <p className="text-xs text-text-muted">{t('islandMap.replayHint')}</p>
      {failed && <p role="alert">{t('islandMap.ReplayUnavailable')}</p>}
      {!failed && !current && <p role="status">{t(records ? 'islandMap.noHistory' : 'islandMap.working')}</p>}
      {!!records?.length && <select className="w-full min-w-0" aria-label={t('islandMap.replay')} value={selected} onChange={(e) => setSelected(e.target.value)}>
        {records.map((r) => <option key={r.id} value={r.id}>
          {new Date(r.started).toLocaleString()} · {t(r.mode === 'live' ? 'islandMap.liveRun' : 'islandMap.previewBadge')}
        </option>)}
      </select>}
      {current && data && <>
        <div className="atlas-progress">
          <div className="flex items-center gap-2">
            <button aria-label={t(playing ? 'islandMap.pause' : 'islandMap.play')} disabled={!data.elapsedMs} onClick={() => {
              if (cursor >= data.elapsedMs) setCursor(0);
              setPlaying(!playing);
            }}>{playing ? <Pause /> : <Play />}</button>
            <span className="flex-1 text-xs tabular-nums">{seconds(cursor)} / {seconds(data.elapsedMs)}</span>
            <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))} aria-label={t('islandMap.playSpeed')}>
              {[1, 2, 4, 8].map((s) => <option key={s} value={s}>{s}×</option>)}
            </select>
          </div>
          <input type="range" className="mt-1 w-full" aria-label={t('islandMap.timeline')} min={0} max={data.elapsedMs} value={Math.round(cursor)}
            onChange={(ev) => { setPlaying(false); setCursor(Number(ev.target.value)); }} />
        </div>
        <dl>
          <dt>{t('islandMap.runOutcome')}</dt><dd>{t('islandMap.' + current.outcome, current.outcome)}</dd>
          <dt>{t('islandMap.errorCells')}</dt><dd>{current.errorCells == null ? '—' : current.errorCells.toFixed(2) + ' ' + t('islandMap.cells')}</dd>
          <dt>{t('islandMap.elapsed')}</dt><dd>{seconds(current.elapsedMs)}</dd>
          <dt>{t('islandMap.mapOpens')}</dt><dd>{current.opens}</dd>
          <dt>{t('islandMap.collisions')}</dt><dd>{current.collisions}</dd>
          <dt>{t('islandMap.replans')}</dt><dd>{current.replans}</dd>
          {current.turns != null && <><dt>{t('islandMap.turns')}</dt><dd>{current.turns}</dd></>}
          {current.mapMs != null && <><dt>{t('islandMap.mapTime')}</dt><dd>{seconds(current.mapMs)}</dd></>}
        </dl>
        {current.reason && <p className="break-words text-xs text-red-500">{t('islandMap.' + current.reason, current.reason)}</p>}
        {data.truncated && <p className="text-xs text-text-muted">{t('islandMap.truncated')}</p>}
      </>}
    </section>
    <section className="grid gap-2 text-xs">
      {Object.entries(replayColors).map(([name, color]) => <span key={name} className="flex items-center gap-2">
        <span style={{ backgroundColor: color }} className="inline-block h-1.5 w-5 rounded-full" />
        {t('islandMap.legend_' + name)}
      </span>)}
    </section>
  </>;
}
