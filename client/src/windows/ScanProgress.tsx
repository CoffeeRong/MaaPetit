import { useTranslation } from 'react-i18next';
import { Map as MapIcon, ScanLine, X } from 'lucide-react';
import type { MinimapSnapshot } from '@/island/minimapTypes';

const stages = [
  ['opening', 'zooming', 'anchoring'],
  ['sweeping', 'recapture'],
  ['stitching', 'analysis'],
  ['trees', 'registration', 'terrain', 'calibrating'],
  ['saving'],
];

export function ScanProgress({ snapshot, onClose }: { snapshot: MinimapSnapshot; onClose?: () => void }) {
  const { t } = useTranslation();
  const { scan, phase, planet_name: planet } = snapshot;
  if (!scan) return null;
  const { cells, retry, attempts } = scan;
  const stage = stages.findIndex((group) => group.includes(phase));
  const current = retry ?? cells[cells.length - 1];
  const visible = retry ? [...cells, retry] : cells;
  const rows = visible.map(([row]) => row);
  const cols = visible.map(([, col]) => col);
  const top = Math.min(0, ...rows);
  const left = Math.min(0, ...cols);
  const height = Math.max(0, ...rows) - top + 1;
  const width = Math.max(0, ...cols) - left + 1;
  return (
    <div data-tauri-drag-region className="absolute inset-0 flex flex-col gap-2 bg-slate-950/90 p-3 text-xs text-slate-100">
      <div data-tauri-drag-region className="flex items-center gap-1.5">
        <MapIcon className="size-4 shrink-0 text-sky-300" />
        <strong data-tauri-drag-region className="min-w-0 flex-1 truncate">
          {t('minimap.buildMap')}{planet && ' · ' + planet}
        </strong>
        {onClose && <button type="button" aria-label={t('minimap.close')} onClick={onClose}
          className="rounded p-1 hover:bg-slate-700"><X className="size-3" /></button>}
      </div>
      <div className="flex gap-1" aria-hidden="true">
        {stages.map(([key], index) => <span key={key} className={`h-1 flex-1 rounded-full ${
          index < stage ? 'bg-teal-400' : index === stage ? 'bg-sky-300' : 'bg-slate-700'}`} />)}
      </div>
      <div role="status" className="flex flex-wrap items-center justify-between gap-1 font-medium tabular-nums">
        <span className={retry ? 'text-amber-300' : 'text-sky-200'}>
          {stage >= 0 ? t('minimap.buildStages.' + phase) : t('minimap.buildMap')}
        </span>
        {stage === 1 && current && <span>{t('minimap.buildPosition', {
          row: Math.abs(current[0]) + 1, col: current[1] - left + 1,
        })}</span>}
      </div>
      <div data-tauri-drag-region className="flex min-h-0 flex-1 items-center justify-center">
        {current ? <svg aria-hidden="true" viewBox={`${left} ${top} ${width} ${height}`}
          style={{ maxWidth: width * 26, maxHeight: height * 26 }}
          className="pointer-events-none size-full">
          {visible.map(([row, col], index) => (
            <rect key={index} x={col + .06} y={row + .06} width=".88" height=".88" rx=".17"
              fill={index === visible.length - 1 && stage === 1 ? retry ? '#fbbf24' : '#bae6fd' : '#14b8a6'} />
          ))}
        </svg> : <ScanLine className="size-9 text-sky-300" />}
      </div>
      <div className="flex flex-wrap justify-between gap-1 text-xs text-slate-300 tabular-nums">
        <span>{t('minimap.buildTiles', { count: cells.length })}</span>
        <span>{t('minimap.buildRetries', { count: attempts })}</span>
      </div>
    </div>
  );
}
