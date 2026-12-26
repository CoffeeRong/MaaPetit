import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { Ban, Compass, Crosshair, Layers3, Map, MapPin, MonitorUp, Navigation, RefreshCw, ScanLine, Star, Trash2, Trees, Waypoints } from 'lucide-react';
import { toast } from 'sonner';
import type { IslandSummary, MinimapOverridesPatch, RectTuple } from '@/windows/minimapTypes';
import { useIslandCatalog, useIslandLayers } from './useIslandMap';
import { cellLabel, mapState, type MapLayer, type MapTool, type Point } from './geometry';
import MapSurface from './MapSurface';
import './islandMap.css';

function IslandWorkspace({ island, generation }: { island: IslandSummary; generation: number }) {
  const { t } = useTranslation();
  const { atlas, error, snapshot, saveEdits } = useIslandLayers(island, generation);
  const [layer, setLayer] = useState<MapLayer>(island.has_scan ? 'scan' : 'cache');
  const [tool, setTool] = useState<MapTool>('point');
  const [showTrees, setShowTrees] = useState(true);
  const [showTrail, setShowTrail] = useState(true);
  const [marker, setMarker] = useState<Point | null>(null);
  const [name, setName] = useState('');
  const [origin, setOrigin] = useState<Point | null>(null);
  const [selection, setSelection] = useState<Point | null>(null);
  const [saving, setSaving] = useState(false);
  const state = mapState(island, snapshot);
  const pins = atlas?.overrides.map_pins ?? [];
  const blocks = atlas?.overrides.nav_blocks ?? [];

  const save = async (patch: MinimapOverridesPatch) => {
    if (saving) return;
    setSaving(true);
    try {
      await saveEdits(patch);
      setMarker(null);
      setTool('point');
    } catch (err) {
      toast.error(String(err));
    } finally {
      setSaving(false);
    }
  };

  const pick = (point: Point, mode: MapTool) => {
    setMarker(null);
    if (mode === 'block') { setTool(mode); return; }
    if (mode === 'marker') { setName(''); setMarker(point); }
    if (mode === 'origin') setOrigin(point);
    if (mode === 'point') setSelection(point);
    setTool('point');
  };
  const block = (rect: RectTuple) => void save({ nav_blocks: [...blocks, rect] });
  if (error || !atlas || (!atlas.scan && !atlas.cache)) {
    return <p className="m-auto p-5 text-text-secondary" role="status">{error || t(atlas ? 'islandMap.imageError' : 'islandMap.loading')}</p>;
  }
  const source = ['pano', 'flat', 'game_cache', 'flat_cache'].includes(island.map_source)
    ? island.map_source : 'flat';
  return (
    <div className="atlas-workspace">
      <div className="flex min-h-0 min-w-0 flex-col gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <div role="group" aria-label={t('islandMap.layers')} className="atlas-group">
            {(['scan', 'cache', 'blend'] as const).map((item) =>
              <button key={item} aria-pressed={layer === item} disabled={(item !== 'cache' && (!island.has_scan || !atlas.scan)) || (item !== 'scan' && !atlas.cache)}
                onClick={() => setLayer(item)}>{item === 'blend' && <Layers3 />}{t('islandMap.' + item)}</button>)}
          </div>
          <button aria-pressed={showTrees} onClick={() => setShowTrees(!showTrees)}><Trees />{t('islandMap.trees')}</button>
          <button aria-pressed={showTrail} onClick={() => setShowTrail(!showTrail)}><Waypoints />{t('islandMap.trail')}</button>
        </div>
        <MapSurface {...{ island, atlas, snapshot, layer, tool, selection, origin, showTrees, showTrail }}
          onPick={pick} onBlock={block} />
        <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-text-muted">
          <span>{t(tool === 'block' ? 'islandMap.blockHint' : 'islandMap.legend')}</span>
          <span className="flex items-center gap-1"><Crosshair />
            {snapshot?.gps?.mode === 'rehearse' ? t('islandMap.previewOnly') :
              snapshot?.pose ? cellLabel(snapshot.pose, island) : t('islandMap.notLocated')}</span>
        </div>
      </div>
      <aside className="atlas-side" aria-label={t('islandMap.route')}>
        <section>
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2><Navigation />{t('islandMap.route')}</h2>
            <span className="atlas-state">{t('islandMap.' + state)}</span>
          </div>
          <div className="grid grid-cols-2 gap-1">
            <button aria-pressed={tool === 'origin'} onClick={() => setTool('origin')}><Crosshair />{t('islandMap.origin')}</button>
            <button aria-pressed={tool === 'point'} onClick={() => setTool('point')}><MapPin />{t('islandMap.point')}</button>
          </div>
          <dl className="mt-3">
            <dt>{t('islandMap.start')}</dt><dd>{origin ? cellLabel(origin, island) : t('islandMap.noStart')}</dd>
            <dt>{t('islandMap.target')}</dt><dd>{selection ? cellLabel(selection, island) : t('islandMap.noPoint')}</dd>
          </dl>
          <p className="mt-2 text-xs text-text-muted">{t('islandMap.originHint')}</p>
        </section>
        <section>
          <h2 className="mb-2"><Star />{t('islandMap.marks')}</h2>
          <div className="grid grid-cols-2 gap-1">
            <button aria-pressed={tool === 'marker'} onClick={() => setTool('marker')}><Star />{t('islandMap.marker')}</button>
            <button aria-pressed={tool === 'block'} onClick={() => setTool(tool === 'block' ? 'point' : 'block')}><Ban />{t('islandMap.block')}</button>
          </div>
          {marker && <form className="mt-2 flex flex-wrap gap-1" onSubmit={(event) => {
            event.preventDefault();
            if (name.trim()) void save({ map_pins: [...pins, { ...marker, name: name.trim() }] });
          }}>
            <input autoFocus maxLength={64} className="w-full" aria-label={t('islandMap.name')} value={name}
              placeholder={t('islandMap.name') + '  ·  ' + cellLabel(marker, island)} onChange={(e) => setName(e.target.value)} />
            <button disabled={saving || !name.trim()} className="atlas-primary">{t('islandMap.save')}</button>
            <button type="button" onClick={() => setMarker(null)}>{t('islandMap.cancel')}</button>
          </form>}
          {!marker && !pins.length && !blocks.length && <p className="mt-2 text-xs text-text-muted">{t('islandMap.noMarks')}</p>}
          {pins.map((pin, i) => <div key={i} className="mt-1 flex items-center gap-1">
            <button title={t('islandMap.fitPin')} className="min-w-0 flex-1" onClick={() => pick(pin, 'point')}>
              <span className="flex-1 truncate text-left">{pin.name}</span><span className="text-xs text-text-muted">{cellLabel(pin, island)}</span>
            </button>
            <button disabled={saving} title={t('islandMap.remove')} onClick={() => void save({ map_pins: pins.filter((_, idx) => idx !== i) })}><Trash2 /></button>
          </div>)}
          {blocks.map(([x, y, w, h], i) => <div key={i} className="mt-1 flex items-center gap-2 text-xs text-text-secondary">
            <Ban /><span className="flex-1">{cellLabel({ x, y }, island)} · {Math.ceil(w / island.tile_px)} × {Math.ceil(h / island.tile_px)}</span>
            <button disabled={saving} title={t('islandMap.remove')} onClick={() => void save({ nav_blocks: blocks.filter((_, idx) => idx !== i) })}><Trash2 /></button>
          </div>)}
        </section>
        <section>
          <h2 className="mb-2"><Layers3 />{t('islandMap.details')}</h2>
          <dl>
            <dt>{t('islandMap.source')}</dt><dd>{t('islandMap.' + source)}</dd>
            <dt>{t('islandMap.dimensions')}</dt><dd>{Math.ceil(island.pano_w / island.tile_px)} × {Math.ceil(island.pano_h / island.tile_px)} {t('islandMap.cells')}</dd>
            <dt>{t('islandMap.trees')} / {t('islandMap.fruit')}</dt><dd>{island.tree_count} / {island.fruit_count}</dd>
            <dt>{t('islandMap.time')}</dt><dd>{island.updated_at?.replace('T', ' ').slice(0, 16) || '—'}</dd>
            <dt>{t('islandMap.version')}</dt><dd title={island.map_revision}>{island.map_revision.slice(0, 8)}</dd>
          </dl>
          <p className="mt-2 text-xs text-text-muted">{t('islandMap.updateHint')}</p>
        </section>
      </aside>
    </div>
  );
}

export default function IslandMapPage({ onTasks }: { onTasks: () => void }) {
  const { t } = useTranslation();
  const { islands, island, select, refresh, generation, error } = useIslandCatalog();
  const ready = island && island.map_revision && island.pano_w && island.pano_h;
  return (
    <div className="atlas-page">
      <header className="flex flex-wrap items-center gap-2">
        <h1 className="mr-2 flex items-center gap-2 text-lg font-semibold"><Map className="text-accent" />{t('islandMap.title')}</h1>
        {island && <select className="min-w-0 max-w-[220px]" value={island.island_id} onChange={(event) => select(event.target.value)} aria-label={t('islandMap.activeMap')}>
          {islands?.map((entry) => <option key={entry.island_id} value={entry.island_id}>{entry.planet_name} · {entry.island_id.slice(-6)}</option>)}
        </select>}
        <button title={t('islandMap.refresh')} onClick={refresh}><RefreshCw /></button>
        <div className="flex-1" />
        <button onClick={onTasks}><ScanLine />{t('islandMap.tasks')}</button>
        <button disabled={!ready} onClick={() => void invoke('open_minimap_window', { islandId: island?.island_id, editMode: false })
          .catch((err) => toast.error(String(err)))}><MonitorUp />{t('islandMap.overlay')}</button>
      </header>
      {ready && !error ? <IslandWorkspace key={island.island_id + ':' + island.map_revision} island={island} generation={generation} />
        : <div className="m-auto flex max-w-sm flex-col items-center gap-4 p-4 text-center" role="status">
          <Compass className="text-accent" />
          <h2>{error || t(!islands ? 'islandMap.working' : island ? 'islandMap.' + mapState(island, null) : 'islandMap.empty')}</h2>
          {islands && !island && <p className="text-text-secondary">{t('islandMap.setup')}</p>}
          {error ? <button onClick={refresh}>{t('islandMap.retry')}</button> :
            islands && <button className="atlas-primary" onClick={onTasks}><ScanLine />{t('islandMap.tasks')}</button>}
        </div>}
    </div>
  );
}
