import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CheckCircle2, Clock3, Database, Map as MapIcon, ScanLine, TriangleAlert, X } from 'lucide-react';
import type { MinimapSnapshot } from '@/island/minimapTypes';
import './scanProgress.css';

const photoStages = [
  ['opening', 'zooming', 'anchoring', 'measuring', 'reanchoring'],
  ['sweeping', 'recapture', 'preflight'], ['stitching', 'analysis'],
  ['trees', 'registration', 'terrain', 'calibrating'], ['saving'],
];
const cacheStages = [['analysis'], ['terrain'], ['saving']];
const formatTime = (ms: number) => [Math.floor(ms / 60000), Math.floor(ms / 1000) % 60]
  .map(n => String(n).padStart(2, '0')).join(':');

function ScanTime({ snapshot }: { snapshot: MinimapSnapshot }) {
  const { t } = useTranslation();
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    if (!snapshot.active) return;
    const interval = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(interval);
  }, [snapshot.active]);
  if (snapshot.scan?.elapsed_ms == null) return null;
  const extra = snapshot.active ? Math.max(0, now - snapshot.updated_at_ms) : 0;
  return <span className="scan-time">
    <Clock3 size={12} /> {formatTime(snapshot.scan.elapsed_ms + extra)}
    {snapshot.active && snapshot.scan.stage_ms != null && <small>
      {t('minimap.stageTime')} {formatTime(snapshot.scan.stage_ms + extra)}
    </small>}
  </span>;
}

export function ScanProgress({ snapshot, onClose }: { snapshot: MinimapSnapshot; onClose?: () => void }) {
  const { t } = useTranslation();
  const { scan, phase, planet_name: planet } = snapshot;
  if (!scan) return null;
  const { cells, retry, attempts, size } = scan;
  const cache = scan.mode === 'game_cache';
  const mode = ['flat_cache', 'flat', 'game_cache', 'pano', 'visual'].includes(scan.mode ?? '') ? scan.mode : 'pano';
  const stages = cache ? cacheStages : photoStages;
  const failed = phase === 'failed';
  const ready = phase === 'ready';
  const step = scan.stage ?? phase;
  const stage = stages.findIndex(group => group.includes(step));
  const current = retry ?? cells[cells.length - 1];
  const visible = retry ? [...cells, retry] : cells;
  const rows = visible.map(([row]) => row);
  const cols = visible.map(([, col]) => col);
  const top = Math.min(0, ...rows);
  const left = Math.min(0, ...cols);
  const height = Math.max(0, ...rows) - top + 1;
  const width = Math.max(0, ...cols) - left + 1;
  const label = stage < 0 ? t('minimap.buildMap') : t('minimap.buildStages.' + step);
  const Symbol = ready ? CheckCircle2 : failed ? TriangleAlert : cache ? Database : ScanLine;
  const readyKey = cache ? 'islandMap.terrain' : mode === 'visual' ? 'islandMap.visual_ready' : 'minimap.buildReady';
  const notice = scan.reason ? t('islandMap.' + scan.reason, {
    row: scan.row, next: scan.row == null ? undefined : scan.row + 1, col: scan.column,
    defaultValue: t('islandMap.terrainUnverified'),
  }) : '';
  const message = failed ? notice || t('islandMap.terrainUnverified') : ready ? t(readyKey) : label;
  const partial = ready && mode === 'visual' && notice;
  return (
    <div className="scan-host" data-tauri-drag-region="deep">
      <div className="scan-card" data-outcome={failed ? 'failed' : ready ? 'ready' : retry ? 'retry' : ''}>
        <header>
          {cache ? <Database size={15} /> : <MapIcon size={15} />}
          <strong>{t('islandMap.' + mode)}{planet && ' · ' + planet}</strong>
          <ScanTime snapshot={snapshot} />
          {onClose && <button type="button" aria-label={t('minimap.close')} onClick={onClose}><X size={14} /></button>}
        </header>
        <div className="scan-steps" aria-hidden="true">
          {stages.map(([key], index) => <i key={key} data-done={ready || index < stage} data-here={index === stage} />)}
        </div>
        <div role="status" className="scan-status">
          <strong>{failed ? label + ' · ' + t('minimap.buildFailed') : message}</strong>
          {stage === 1 && !cache && current && !failed && <span>{t('minimap.buildPosition', {
            row: Math.abs(current[0]) + 1, col: current[1] - left + 1,
          })}</span>}
          {ready && <span>#{snapshot.island_id.slice(-6)}</span>}
        </div>
        <div className="scan-main">
          {failed || ready || !current ? <div className="scan-outcome">
            <Symbol size={26} />
            {failed && <span>{message}</span>}
            {partial && <span className="scan-notice">{notice}</span>}
            {ready && !partial && <span>{cache ? t('islandMap.terrainNotice') : t('islandMap.trees') + ' · ' + snapshot.trees.length}</span>}
            {!ready && !failed && cache && <span>{t('islandMap.previewBadge')}</span>}
          </div> : <svg aria-hidden="true" viewBox={`${left} ${top} ${width} ${height}`}
            style={{ maxWidth: width * 26, maxHeight: height * 26 }}>
            {visible.map(([row, col], index) => (
              <rect key={index} x={col + .07} y={row + .07} width=".86" height=".86" rx=".18"
                fill={index === visible.length - 1 && stage === 1 ? retry ? '#fbbf24' : '#e1f5ff' : '#32baaa'} />
            ))}
          </svg>}
        </div>
        <footer>
          {cache ? <span>{t('islandMap.terrain')}</span> : <>
            <b>{t('minimap.buildTiles', { count: cells.length })}</b>
            {current && !size && <span>{width} × {height}</span>}
            <span>{partial ? t('islandMap.trees') + ' · ' + snapshot.trees.length : t('minimap.buildRetries', { count: attempts })}</span>
          </>}
          {size && <span>{size.join(' × ')} {cache ? t('islandMap.cells') : 'px'}</span>}
        </footer>
      </div>
    </div>
  );
}
