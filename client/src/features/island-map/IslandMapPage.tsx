import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { Ban, Compass, Crosshair, Layers3, Map, MonitorUp, RefreshCw, Route, ScanLine, History, Footprints, Star, Trash2, Trees, Waypoints } from 'lucide-react';
import { toast } from 'sonner';
import { PageHeader } from '@/components/ui/PageFrame';
import type { IslandSummary, MinimapOverridesPatch, RectTuple } from '@/island/minimapTypes';
import { useIslandCatalog } from './catalog/useIslandCatalog';
import { useIslandLayers } from './catalog/useIslandLayers';
import { cellLabel, mapState, type MapLayer, type MapTool, type Point } from './geometry';
import MapSurface from './MapSurface';
import TreeReviewPanel from './catalog/TreeReviewPanel';
import PlayerNameplate from './catalog/PlayerNameplate';
import ScanActions from './catalog/ScanActions';
import RoutePanel from './RoutePanel';
import RouteBook from './RouteBook';
import { usePatrol } from './usePatrol';
import PatrolPanel from './PatrolPanel';
import ReplayPanel from './ReplayPanel';
import type { ReplayFrame } from './replay';
import { useRouteEditor } from './useRouteEditor';
import './islandMap.css';

const workspaceModes = [
  ['route', Route], ['treeReview', Trees], ['patrol', Footprints], ['replay', History],
] as const;
const photoModes = [['route', Star], ['treeReview', Trees]] as const;

function IslandWorkspace({ island, generation, onTasks, devMode, openCopy }: {
  island: IslandSummary; generation: number; devMode: boolean; onTasks: () => void; openCopy: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { atlas, error, snapshot, saveEdits } = useIslandLayers(island, generation);
  const visual = island.map_source === 'visual';
  const [layer, setLayer] = useState<MapLayer>(island.has_scan ? 'scan' : 'cache');
  const [mode, setMode] = useState<'route' | 'treeReview' | 'patrol' | 'replay'>(visual ? 'treeReview' : 'route');
  const [chosenTree, selectTree] = useState<string>();
  const [replay, setReplay] = useState<ReplayFrame>();
  const [tool, setTool] = useState<MapTool>(island.has_scan ? 'point' : 'origin');
  const [showTrees, setShowTrees] = useState(true);
  const [showTrail, setShowTrail] = useState(true);
  const [showPlayer, setShowPlayer] = useState(true);
  const [showPath, setShowPath] = useState(true);
  const [showObstacles, setShowObstacles] = useState(true);
  const [level, setLevel] = useState<number | null>(null);
  const elevations = snapshot?.gps?.available_layers ?? [];
  const layerFilter = level != null && elevations.includes(level) ? level : null;
  const [marker, setMarker] = useState<Point | null>(null);
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const pins = atlas?.overrides.map_pins ?? [];
  const blocks = atlas?.overrides.nav_blocks ?? [];
  const player = snapshot?.gps?.mode === 'rehearse' || !snapshot?.pose?.confidence ? null : snapshot.pose;
  const lastFix = snapshot?.gps?.last_fix_at_ms;
  const editor = useRouteEditor(island, atlas?.overrides.revision ?? 0, !!blocks.length, snapshot, devMode);
  const { draft, plan } = editor;
  const state = editor.liveStart ? 'located' : mapState(island, null);
  const activeMode = editor.active ? 'route' : mode;
  const planning = activeMode === 'route';
  const reviewing = activeMode === 'treeReview';
  const patrolling = activeMode === 'patrol';
  const patrol = usePatrol(island, atlas?.overrides.revision, patrolling ? 'logging' : undefined);

  const save = async (patch: MinimapOverridesPatch) => {
    if (saving || editor.active) return;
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
    if (visual) { setName(''); setMarker(point); return; }
    if (mode === 'block') { setTool(mode); return; }
    if (mode === 'marker') { setName(''); setMarker(point); }
    if (mode === 'origin') editor.edit({ ...draft, start: point });
    if (mode === 'searchHint') editor.setSearchHint(point);
    if (mode === 'point') editor.add(point);
    setTool('point');
  };
  const block = (rect: RectTuple) => {
    if (patrolling && tool === 'area') {
      patrol.edit({ area: rect });
      setTool('point');
    } else if (planning && tool === 'block') void save({ nav_blocks: [...blocks, rect] });
  };
  if (error || !atlas || (!atlas.scan && !atlas.cache)) {
    return <p className="m-auto p-5 text-text-secondary" role="status">{error || t(atlas?.imagesLoaded ? 'islandMap.imageError' : 'islandMap.loading')}</p>;
  }
  const source = ['pano', 'flat', 'game_cache', 'flat_cache', 'visual'].includes(island.map_source)
    ? island.map_source : 'flat';
  return (
    <div className="atlas-workspace">
      <div className="flex min-h-0 min-w-0 flex-col gap-2">
        {visual ? <div className="atlas-tools"><strong>{t('islandMap.visual')}</strong>
          <span className="text-xs text-text-secondary">{island.pano_w} × {island.pano_h} px</span>
        </div> : <div className="atlas-tools">
          <div role="group" aria-label={t('islandMap.layers')} className="atlas-group mr-auto">
            {(['scan', 'cache', 'blend'] as const).map((item) =>
              <button key={item} aria-pressed={layer === item} disabled={(item !== 'cache' && (!island.has_scan || !atlas.scan)) || (item !== 'scan' && !atlas.cache)}
                onClick={() => setLayer(item)}>{item === 'blend' && <Layers3 />}{t('islandMap.' + item)}</button>)}
          </div>
          {island.has_scan && !reviewing && <button aria-pressed={showTrees} onClick={() => setShowTrees(!showTrees)}><Trees />{t('islandMap.trees')}</button>}
          {island.has_scan && activeMode !== 'replay' && <button aria-pressed={showTrail} onClick={() => setShowTrail(!showTrail)}><Waypoints />{t('islandMap.trail')}</button>}
          <details className="atlas-options">
            <summary>{t('islandMap.layers')}</summary>
            <div className="atlas-float">
              {island.has_scan && <label><input type="checkbox" checked={showPlayer} onChange={() => setShowPlayer(!showPlayer)} />{t('islandMap.player')}</label>}
              <label><input type="checkbox" checked={showPath} onChange={() => setShowPath(!showPath)} />{t('islandMap.path')}</label>
              <label><input type="checkbox" checked={showObstacles} onChange={() => setShowObstacles(!showObstacles)} />{t('islandMap.obstacles')}</label>
              {elevations.length > 1 && <select aria-label={t('islandMap.elevation')} value={layerFilter ?? ''}
                onChange={(ev) => setLevel(ev.target.value ? Number(ev.target.value) : null)}>
                <option value="">{t('minimap.layerAll')}</option>
                {elevations.map((l) => <option key={l} value={l}>L{l}</option>)}
              </select>}
            </div>
          </details>
        </div>}
        <MapSurface key={activeMode} {...{ island, atlas, layer, tool, showTrees, showTrail, showPlayer, showPath, showObstacles, layerFilter }}
          review={reviewing ? { selected: chosenTree, select: id => { if (!saving) selectTree(id); } } : undefined}
          snapshot={reviewing || activeMode === 'replay' ? null : snapshot} replay={activeMode === 'replay' ? replay : undefined} readOnly={activeMode === 'replay'}
          player={reviewing || activeMode === 'replay' ? null : editor.liveStart}
          patrol={patrolling ? patrol.layer : undefined} onSite={patrol.focus}
          searchHint={planning ? editor.searchHint : null}
          selection={planning ? marker : null} origin={planning ? plan?.start ?? draft.start : null} goals={planning ? draft.goals : []}
          actualGoals={planning ? plan?.goals : undefined} path={planning ? plan?.path : undefined} onPick={pick} onBlock={block} />
        <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-text-muted">
          <span>{t(reviewing ? 'islandMap.treeHint' : activeMode === 'replay' ? 'islandMap.replayHint' :
            patrolling ? tool === 'area' ? 'islandMap.areaHint' : 'islandMap.patrolHint' : tool === 'block' ? 'islandMap.blockHint' :
              tool === 'searchHint' ? 'islandMap.searchHelp' : 'islandMap.legend')}</span>
          <span className="flex items-center gap-1"><Crosshair />
            {player?.source === 'nav_v2_estimate' && <span>{t('islandMap.predictedPosition')}</span>}
            {visual ? t('islandMap.visual') : !island.has_scan || snapshot?.gps?.mode === 'rehearse' ? t('islandMap.previewOnly') :
              editor.liveStart ? cellLabel(editor.liveStart, island) : t('islandMap.notLocated')}
            {player && snapshot?.gps && <span>· L{snapshot.gps.display_layer}</span>}
            {player && Number.isFinite(player.z) && <span>· {player.z!.toFixed(1)} m</span>}
            {player && <span>· {t('islandMap.confidence')} {Math.round(player.confidence * 100)}%</span>}
            {!!lastFix && <span>· {t('islandMap.lastFix', { time: new Date(lastFix).toLocaleTimeString() })}</span>}
          </span>
        </div>
      </div>
      <aside className="atlas-side" aria-label={t('islandMap.route')}>
        {visual && <p className="atlas-note" role="status">{t('islandMap.VisualOnly')}</p>}
        {island.has_scan ? <div className="atlas-modes" role="group" aria-label={t('islandMap.title')}>
          {(visual ? photoModes : workspaceModes).map(([item, Icon]) =>
            <button key={item} title={t('islandMap.' + item)} disabled={saving || (editor.active && item !== 'route')}
              aria-pressed={activeMode === item} onClick={() => {
                if (item === mode) return;
                if (item === 'treeReview' && island.has_scan) setLayer('scan');
                setMode(item); setTool('point'); setMarker(null); setReplay(undefined);
              }}>
              <Icon /><span>{t('islandMap.' + (visual && item === 'route' ? 'marks' : item))}</span>
            </button>)}
        </div> : <p role="status" className="atlas-note">{t('islandMap.terrainHelp')}</p>}
        {island.tree_review_of && <details className="atlas-note">
          <summary><Trees />{t('islandMap.readyForReview')} · {island.tree_count}</summary>
          <p>{t('islandMap.treeCopyHint', { trees: island.tree_count, original: island.tree_review_of.slice(-6) })}</p>
        </details>}
        {activeMode === 'replay' && <ReplayPanel island={island} onFrame={setReplay} />}
        {reviewing && atlas && <TreeReviewPanel {...{ island, atlas, save, openCopy }}
          selected={chosenTree} select={selectTree} busy={saving} setBusy={setSaving} />}
        {patrolling && <PatrolPanel {...{ island, patrol, tool, setTool, onTasks }} />}
        {planning && <>
        {!visual && <RoutePanel {...{ island, tool, setTool, editor, state }} />}
        {!visual && <RouteBook island={island} editor={editor} />}
        <section>
          <h2 className="mb-2"><Star />{t('islandMap.marks')}</h2>
          {visual ? <p>{t('islandMap.photoPin')}</p> : <div className="grid grid-cols-2 gap-1">
            <button disabled={editor.active} aria-pressed={tool === 'marker'} onClick={() => setTool('marker')}><Star />{t('islandMap.marker')}</button>
            <button disabled={editor.active} aria-pressed={tool === 'block'} onClick={() => setTool(tool === 'block' ? 'point' : 'block')}><Ban />{t('islandMap.block')}</button>
          </div>}
          {marker && <form className="mt-2 flex flex-wrap gap-1" onSubmit={(event) => {
            event.preventDefault();
            if (name.trim()) void save({ map_pins: [...pins, { ...marker, name: name.trim() }] });
          }}>
            <input autoFocus maxLength={64} className="w-full" aria-label={t('islandMap.name')} value={name}
              placeholder={t('islandMap.name') + '  ·  ' + cellLabel(marker, island)} onChange={(e) => setName(e.target.value)} />
            <button disabled={saving || editor.active || !name.trim()} className="atlas-primary">{t('islandMap.save')}</button>
            <button type="button" onClick={() => setMarker(null)}>{t('islandMap.cancel')}</button>
          </form>}
          {!marker && !pins.length && !blocks.length && <p className="mt-2 text-xs text-text-muted">{t('islandMap.noMarks')}</p>}
          {pins.map((pin, i) => <div key={i} className="mt-1 flex items-center gap-1">
            <button title={visual ? pin.name : t('islandMap.fitPin')} disabled={visual} className="min-w-0 flex-1" onClick={() => pick(pin, 'point')}>
              <span className="flex-1 truncate text-left">{pin.name}</span><span className="text-xs text-text-muted">{cellLabel(pin, island)}</span>
            </button>
            <button disabled={saving || editor.active} title={t('islandMap.remove')} onClick={() => void save({ map_pins: pins.filter((_, idx) => idx !== i) })}><Trash2 /></button>
          </div>)}
          {blocks.map(([x, y, w, h], i) => <div key={i} className="mt-1 flex items-center gap-2 text-xs text-text-secondary">
            <Ban /><span className="flex-1">{cellLabel({ x, y }, island)} · {Math.ceil(w / island.tile_px)} × {Math.ceil(h / island.tile_px)}</span>
            <button disabled={saving || editor.active} title={t('islandMap.remove')} onClick={() => void save({ nav_blocks: blocks.filter((_, idx) => idx !== i) })}><Trash2 /></button>
          </div>)}
        </section>
        </>}
        <details className="atlas-metadata">
          <summary><Layers3 />{t('islandMap.details')} · {t('islandMap.' + source)}</summary>
          <dl>
            <dt>{t('islandMap.source')}</dt><dd>{t('islandMap.' + source)}</dd>
            <dt>{t('islandMap.dimensions')}</dt><dd>{visual ? `${island.pano_w} × ${island.pano_h} px`
              : `${Math.ceil(island.pano_w / island.tile_px)} × ${Math.ceil(island.pano_h / island.tile_px)} ${t('islandMap.cells')}`}</dd>
            <dt>{t('islandMap.trees')} / {t('islandMap.fruit')}</dt><dd>{island.tree_count} / {island.fruit_count}</dd>
            <dt>{t('islandMap.time')}</dt><dd>{island.updated_at?.replace('T', ' ').slice(0, 16) || '—'}</dd>
            <dt>{t('islandMap.version')}</dt><dd title={island.map_revision}>{island.map_revision.slice(0, 8)}</dd>
          </dl>
          {!visual && <p className="mt-2 text-xs text-text-muted">{t('islandMap.updateHint')}</p>}
        </details>
      </aside>
    </div>
  );
}

export default function IslandMapPage({ onTasks, devMode = false }: { onTasks: () => void; devMode?: boolean }) {
  const { t } = useTranslation();
  const { islands, island, preview, select, refresh, generation, error, changed } = useIslandCatalog();
  const openMap = (id: string) => { select(id); refresh(); };
  const ready = island && island.map_revision && island.pano_w && island.pano_h;
  const related = island?.tree_review_of
    ? islands?.find(entry => entry.island_id === island.tree_review_of)
    : island && islands?.find(entry => entry.tree_review_of === island.island_id);
  return (
    <div className="atlas-page">
      <PageHeader
        title={t('islandMap.title')}
        className="atlas-header"
        leading={<>
          <h1><Map className="text-accent" /><span>{t('islandMap.title')}</span></h1>
          {island && <select className="atlas-map-picker" title={island.planet_name + ' · ' + island.island_id.slice(-6)} value={island.island_id} onChange={(event) => select(event.target.value)} aria-label={t('islandMap.activeMap')}>
            {islands?.map((entry) => <option key={entry.island_id} value={entry.island_id}>
              {entry.planet_name} · {entry.island_id.slice(-6)}{entry.tree_review_of
                ? ' · ' + t('islandMap.reviewCopy') : entry.map_source === 'visual' ? ' · ' + t('islandMap.visual')
                  : entry.map_source === 'game_cache' ? ' · ' + t('islandMap.terrain') : ''}
            </option>)}
          </select>}
          {related && <button className="atlas-related" onClick={() => select(related.island_id)}>
            {t(related.tree_review_of ? 'islandMap.reviewCopy' : 'islandMap.originalMap')} · {related.island_id.slice(-6)}
          </button>}
          <button aria-label={t('islandMap.refresh')} title={t('islandMap.refresh')} onClick={refresh}><RefreshCw /></button>
        </>}
        actions={<>
          <PlayerNameplate />
          <ScanActions refresh={refresh} preview={preview} openMap={openMap} />
          <button className="atlas-command" aria-label={t('islandMap.tasks')} title={t('islandMap.tasks')} onClick={onTasks}>
            <ScanLine /><span>{t('islandMap.tasks')}</span>
          </button>
          <button className="atlas-command" title={t('islandMap.overlay')} aria-label={t('islandMap.overlay')} disabled={!ready} onClick={() => void invoke('open_minimap_window', { islandId: island?.island_id, editMode: false })
            .catch((err) => toast.error(String(err)))}><MonitorUp /><span>{t('islandMap.overlay')}</span></button>
        </>}
      />
      {changed && ready && <p className="text-xs text-text-secondary" role="status">{t('islandMap.nextMap')}</p>}
      {ready && !error ? <IslandWorkspace key={island.island_id + ':' + island.map_revision} island={island} generation={generation}
        onTasks={onTasks} devMode={devMode} openCopy={openMap} />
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
