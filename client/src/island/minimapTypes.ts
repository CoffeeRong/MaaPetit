/** 悬浮小地图前后端共享数据结构（与 Python `minimap_bridge.py` / Rust `minimap.rs` 严格对齐）。 */

export type MinimapViewMode = 'follow' | 'overview';

export type MinimapBaseLayer = 'scan' | 'cache';

export type MinimapWindowMode = 'overlay' | 'windowed';

export type MinimapEditTool = 'navigate' | 'toggle' | 'include_rect' | 'exclude_rect';

export type MinimapTreeState =
  | 'pending'
  | 'target'
  | 'done'
  | 'excluded'
  | 'unreachable'
  | 'false_positive';

export interface MinimapSettings {
  enabled: boolean;
  autoShow: boolean;
  x?: number;
  y?: number;
  width: number;
  height: number;
  /** HUD 不透明度，范围 0.30 – 1.00 */
  opacity: number;
  viewMode: MinimapViewMode;
  /** 局部跟随缩放倍率，范围 0.75 – 3.00 */
  zoom: number;
  /** 切换鼠标穿透 / 编辑态的全局快捷键 */
  editHotkey: string;
  /** 窗口形态：overlay=透明置顶悬浮 / windowed=独立原生标题栏窗口 */
  windowMode: MinimapWindowMode;
  /** 悬浮模式下是否允许被截屏工具捕获（默认 false 开启防截屏保护；窗口模式下恒允许） */
  allowCapture: boolean;
  /** 底图源：scan=扫描底图 / cache=缓存地形底图 */
  baseLayer?: MinimapBaseLayer;
  /** 是否显示 GPS 历史轨迹与观测纠偏标记 */
  showTrail?: boolean;
}

export const DEFAULT_MINIMAP_SETTINGS: MinimapSettings = {
  enabled: false,
  autoShow: true,
  width: 300,
  height: 300,
  opacity: 0.88,
  viewMode: 'follow',
  zoom: 1.5,
  editHotkey: 'Alt+Shift+M',
  windowMode: 'overlay',
  allowCapture: false,
  baseLayer: 'scan',
  showTrail: true,
};

export interface MinimapPose {
  x: number;
  y: number;
  yaw_deg: number;
  /** false 表示尚未从 M 图橙箭头/直走观测到真实朝向；此时只画点位，不画误导箭头。 */
  yaw_known?: boolean;
  sigma_xy: number;
  sigma_yaw: number;
  confidence: number;
  source: string;
  /** 垂直高程（米，向上为正，对应 Unity Y）；未知时为 null/undefined。 */
  z?: number | null;
  /** 高程数据来源（"navmesh" | "inferred_tier" | "none"）。 */
  z_source?: string;
  /** 世界坐标 [东西 X, 南北 Y, 高程 Z]（米）；缺缓存或未映射时为 null/undefined。 */
  world_xyz?: [number, number, number | null] | null;
  /** 全景离散网格坐标 [col, row]。 */
  grid_cell?: [number, number] | null;
  /** 游戏世界网格坐标 [gx, gz]。 */
  world_grid_xy?: [number, number] | null;
  /** 离散地形层高（无 NavMesh 缓存时由地形分级推断）。 */
  elevation_tier?: number | null;
  /** 本次位姿所使用的实时位置校准方式（如 "image_recognition" / "axis_intersection"）。 */
  calibration_mode?: string;
}

export interface MinimapWaypoint {
  x: number;
  y: number;
  jump: boolean;
}

export interface MinimapTreeItem {
  id: string;
  x: number;
  y: number;
  approach_x: number;
  approach_y: number;
  species: 'plain' | 'fruit';
  has_fruit_now: boolean;
  state: MinimapTreeState | string;
}

export interface MinimapProgress {
  done: number;
  total: number;
  plain_done: number;
  fruit_done: number;
  shaken: number;
  skipped: number;
}

export interface MinimapObservedFix {
  seq: number;
  pred: [number, number] | null;
  obs: [number, number];
  layer: number;
  error_cells: number;
  reason: string;
}

export interface MinimapGpsState {
  run_id: string;
  mode: 'live' | 'rehearse' | string;
  coordinator_state: string;
  motion_phase: string;
  display_layer: number;
  available_layers: number[];
  camera_yaw_deg: number;
  body_yaw_deg: number;
  drift_cells: number;
  map_opens: number;
  last_fix_at_ms?: number;
  next_anchor_reason: string;
  segment_index: number;
  segment_total: number;
  segment_kind: string;
  base_layer_available: string[];
  /** 实时预测轨迹点 [pano_x, pano_y, layer] */
  predicted_trail: [number, number, number][];
  /** 离散 M 图观测定位锚点（绝不连成连续折线） */
  observed_fixes: MinimapObservedFix[];
  /** 硬障碍格中心 [pano_x, pano_y, layer] */
  hard_obstacles: [number, number, number][];
  /** 软障碍格 [pano_x, pano_y, layer, risk_seconds] */
  soft_obstacles: [number, number, number, number][];
  /** 台阶跳点 [pano_x, pano_y, layer] */
  step_cells: [number, number, number][];
}

export interface MinimapSnapshot {
  schema_version: number;
  updated_at_ms: number;
  map_revision?: string;
  active: boolean;
  task_name: string;
  phase: string;
  status_text: string;
  island_id: string;
  planet_name: string;
  pano_w: number;
  pano_h: number;
  tile_px: number;
  pose: MinimapPose | null;
  current_path: MinimapWaypoint[];
  remaining_route_ids: string[];
  current_target_id: string | null;
  target_xy?: [number, number] | null;
  progress: MinimapProgress;
  /** Adaptive scans report actual samples. The final grid dimensions are not known yet. */
  scan?: {
    id: string;
    mode?: string;
    stage?: string;
    size?: [number, number] | null;
    elapsed_ms?: number;
    stage_ms?: number;
    reason?: string;
    /** One-based fault location, independent of the last frame received. */
    row?: number;
    column?: number | null;
    show_result?: boolean;
    cells: [row: number, col: number][];
    retry: [row: number, col: number] | null;
    attempts: number;
  };
  trees: MinimapTreeItem[];
  overrides_revision: number;
  gps?: MinimapGpsState | null;
}

export type RectTuple = [number, number, number, number];

export interface MapPin { x: number; y: number; name: string }

export type TreeMark = 'plain' | 'fruit' | 'ignore';

export interface MinimapOverrides {
  tree_marks?: Record<string, TreeMark>;
  nav_blocks?: RectTuple[];
  map_pins?: MapPin[];
  revision: number;
  excluded_ids: string[];
  forced_ids: string[];
  runtime_false_positives: string[];
  miss_counts: Record<string, number>;
  include_rects: RectTuple[];
  exclude_rects: RectTuple[];
}

export interface MinimapOverridesPatch {
  tree_marks?: Record<string, TreeMark>;
  nav_blocks?: RectTuple[];
  map_pins?: MapPin[];
  excluded_ids?: string[];
  forced_ids?: string[];
  include_rects?: RectTuple[];
  exclude_rects?: RectTuple[];
  restore_ids?: string[];
}

export interface IslandSummary {
  island_id: string;
  tree_review_of?: string;
  display_bounds?: RectTuple;
  planet_name: string;
  pano_w: number;
  pano_h: number;
  tile_px: number;
  tree_count: number;
  fruit_count: number;
  plain_count: number;
  updated_at: string;
  map_revision: string;
  map_source: string;
  has_grid: boolean;
  has_scan: boolean;
  has_preview: boolean;
  has_terrain: boolean;
}

export interface ViewportTransform {
  scale: number;
  offsetX: number;
  offsetY: number;
  worldW: number;
  worldH: number;
}

export const EMPTY_OVERRIDES: MinimapOverrides = {
  revision: 0,
  excluded_ids: [],
  forced_ids: [],
  runtime_false_positives: [],
  miss_counts: {},
  include_rects: [],
  exclude_rects: [],
};
