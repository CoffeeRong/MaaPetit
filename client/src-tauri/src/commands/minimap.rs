//! Tauri v2 小地图独立窗口（悬浮穿透 / 独立可截屏窗口双模式）、防截图保护切换、
//! 截图保存、原子覆写回写与轻量 `minimap_state.json` 轮询推送。
use super::minimap_logic::{
    default_overrides_value, normalize_base_layer, normalize_window_mode, validate_png_data_url,
    DEFAULT_H, DEFAULT_W, FALLBACK_MARGIN, MAX_SIZE, MIN_SIZE,
};
pub use super::minimap_logic::{
    clamp_rect_to_monitors, merge_overrides_json, validate_island_id, MinimapOverridesPatch,
    MinimapSyncedSettings, MonitorRect, WindowRect,
};
use maapetit_storage::{get_app_data_dir, write_atomic};
use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};
use tauri::{
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, State, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};

pub const MINIMAP_WINDOW_LABEL: &str = "minimap";
const MAX_PANO_BYTES: u64 = 64 * 1024 * 1024;
const MAX_JSON_BYTES: u64 = 8 * 1024 * 1024;

mod catalog;
mod lifecycle;
use lifecycle::{task_id, TaskUpdates};
pub mod history;
pub mod patrol;
pub(crate) mod planner;
pub mod preview;
pub mod route;
pub use catalog::IslandSummary;

#[derive(Debug)]
struct MinimapInner {
    edit_mode: bool,
    preview_island: Option<String>,
    pinned_open: bool,
    auto_show: bool,
    last_geom: Option<WindowRect>,
    opacity: f64,
    view_mode: String,
    zoom: f64,
    language: Option<String>,
    window_mode: String,
    allow_capture: bool,
    base_layer: String,
    show_trail: bool,
}

impl Default for MinimapInner {
    fn default() -> Self {
        Self {
            edit_mode: false,
            preview_island: None,
            pinned_open: false,
            auto_show: false,
            last_geom: None,
            opacity: 0.88,
            view_mode: "follow".to_string(),
            zoom: 1.5,
            language: None,
            window_mode: "overlay".to_string(),
            allow_capture: false,
            base_layer: "scan".to_string(),
            show_trail: true,
        }
    }
}

/// 托管于 Tauri 的悬浮小地图状态；轮询协程由 `watcher_started` 保证全局单实例。
#[derive(Debug, Default)]
pub struct MinimapState {
    inner: Mutex<MinimapInner>,
    annotation_writer: Mutex<()>,
    updates: Mutex<TaskUpdates>,
    watcher_started: AtomicBool,
    watcher_rescan: AtomicBool,
    /// 主窗口真正退出时置位：立刻销毁悬浮窗，并阻止轮询协程把它再次建出来。
    app_exiting: AtomicBool,
}

impl MinimapState {
    fn settings(&self) -> std::sync::MutexGuard<'_, MinimapInner> {
        self.inner.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn annotation_transaction(&self) -> std::sync::MutexGuard<'_, ()> {
        self.annotation_writer.lock().unwrap_or_else(|err| err.into_inner())
    }

    fn start_watcher(&self) -> bool {
        !self.exiting() && self.watcher_started
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
    }

    fn exiting(&self) -> bool {
        self.app_exiting.load(Ordering::SeqCst)
    }

    fn begin_exit(&self) {
        self.app_exiting.store(true, Ordering::SeqCst);
    }

    fn request_rescan(&self) {
        self.watcher_rescan.store(true, Ordering::SeqCst);
    }

    fn take_rescan(&self) -> bool {
        self.watcher_rescan.swap(false, Ordering::SeqCst)
    }

    fn updates(&self) -> std::sync::MutexGuard<'_, TaskUpdates> {
        self.updates.lock().unwrap_or_else(|e| e.into_inner())
    }
}

fn islands_root_dir() -> Result<PathBuf, String> {
    Ok(get_app_data_dir()?.join("cache").join("islands"))
}

fn state_json_path() -> Result<PathBuf, String> {
    Ok(get_app_data_dir()?.join("cache").join("runtime").join("minimap_state.json"))
}

fn resolve_island_dir(id: &str) -> Result<PathBuf, String> {
    let valid = validate_island_id(id)?;
    let root = islands_root_dir()?;
    let target = root.join(&valid);
    if root.exists() && target.exists() {
        let c_root = std::fs::canonicalize(&root).map_err(|e| format!("无法解析缓存根目录: {e}"))?;
        let c_target = std::fs::canonicalize(&target).map_err(|e| format!("无法解析岛屿目录: {e}"))?;
        if !c_target.starts_with(&c_root) {
            return Err("拒绝越界访问岛屿缓存目录。".into());
        }
    }
    Ok(target)
}

fn read_json_limited(path: &Path) -> Result<Option<Value>, String> {
    if !path.is_file() {
        return Ok(None);
    }
    let meta = std::fs::metadata(path).map_err(|e| format!("读取文件元信息失败: {e}"))?;
    if meta.len() > MAX_JSON_BYTES {
        return Err("JSON 文件体积超过安全上限。".into());
    }
    let text = std::fs::read_to_string(path).map_err(|e| format!("读取 JSON 失败: {e}"))?;
    serde_json::from_str::<Value>(text.trim_start_matches('\u{feff}'))
        .map(Some)
        .map_err(|e| format!("解析 JSON 失败: {e}"))
}

fn collect_monitors(app: &AppHandle) -> Vec<MonitorRect> {
    let primary_name = app.primary_monitor().ok().flatten().and_then(|m| m.name().cloned());
    let Ok(list) = app.available_monitors() else { return Vec::new() };
    list.into_iter()
        .map(|m| {
            let sf = m.scale_factor().max(0.5);
            let wa = m.work_area();
            let is_primary = primary_name.as_ref().is_some_and(|pn| m.name().is_some_and(|n| n == pn));
            MonitorRect {
                x: wa.position.x as f64 / sf, y: wa.position.y as f64 / sf,
                width: wa.size.width as f64 / sf, height: wa.size.height as f64 / sf,
                is_primary,
            }
        })
        .collect()
}

fn apply_capture_protection(window: &WebviewWindow, protect: bool) {
    if let Err(err) = window.set_content_protected(protect) {
        log::warn!("set_content_protected(protect={}) failed: {}", protect, err);
    }
    #[cfg(target_os = "windows")]
    {
        match window.hwnd() {
            Ok(raw) => {
                let hwnd = unsafe { winsafe::HWND::from_ptr(raw.0) };
                let affinity = if protect {
                    winsafe::co::WDA::EXCLUDEFROMCAPTURE
                } else {
                    winsafe::co::WDA::NONE
                };
                if let Err(err) = hwnd.SetWindowDisplayAffinity(affinity) {
                    log::warn!("SetWindowDisplayAffinity(protect={}) failed: {}", protect, err);
                }
            }
            Err(err) => log::warn!("Unable to read minimap HWND for capture protection: {}", err),
        }
    }
}

fn apply_window_appearance(window: &WebviewWindow, window_mode: &str, edit_mode: bool, allow_capture: bool) {
    if window_mode == "windowed" {
        let _ = window.set_decorations(true);
        let _ = window.set_skip_taskbar(false);
        let _ = window.set_always_on_top(false);
        let _ = window.set_ignore_cursor_events(false);
        apply_capture_protection(window, false);
    } else {
        let _ = window.set_decorations(false);
        let _ = window.set_skip_taskbar(true);
        let _ = window.set_always_on_top(true);
        let _ = window.set_ignore_cursor_events(!edit_mode);
        apply_capture_protection(window, !allow_capture);
    }
}

fn ensure_minimap_window(app: &AppHandle, state: &Arc<MinimapState>, geom: Option<WindowRect>) -> Result<WebviewWindow, String> {
    if state.exiting() {
        return Err("应用正在退出，不再创建悬浮小地图窗口".into());
    }
    let monitors = collect_monitors(app);
    let (desired, window_mode, edit_mode, allow_capture) = {
        let g = state.settings();
        let d = geom
            .or(g.last_geom)
            .unwrap_or(WindowRect { x: f64::NAN, y: f64::NAN, width: DEFAULT_W, height: DEFAULT_H });
        (d, g.window_mode.clone(), g.edit_mode, g.allow_capture)
    };
    let clamped = clamp_rect_to_monitors(desired, &monitors);
    state.settings().last_geom = Some(clamped);

    if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
        if geom.is_some() {
            let _ = win.set_size(LogicalSize::new(clamped.width, clamped.height));
            let _ = win.set_position(LogicalPosition::new(clamped.x, clamped.y));
        }
        apply_window_appearance(&win, &window_mode, edit_mode, allow_capture);
        return Ok(win);
    }

    let is_windowed = window_mode == "windowed";
    #[cfg_attr(target_os = "macos", allow(unused_mut))]
    let mut builder = WebviewWindowBuilder::new(app, MINIMAP_WINDOW_LABEL, WebviewUrl::App("index.html?window=minimap".into()))
        .title("MaaPetit Minimap")
        .decorations(is_windowed)
        .always_on_top(!is_windowed)
        .skip_taskbar(!is_windowed)
        .shadow(is_windowed)
        .resizable(true)
        .visible(false)
        .focused(false)
        .content_protected(!is_windowed && !allow_capture)
        .inner_size(clamped.width, clamped.height)
        .position(clamped.x, clamped.y);

    #[cfg(not(target_os = "macos"))]
    {
        builder = builder.transparent(true);
    }

    #[cfg(target_os = "windows")]
    if let Some(data_dir) = maapetit_core::webview_data_dir() {
        log::info!("创建悬浮小地图窗口: rect=({:.1}, {:.1}, {:.1}x{:.1}), mode={}, data_dir={}", clamped.x, clamped.y, clamped.width, clamped.height, window_mode, data_dir.display());
        builder = builder.data_directory(data_dir.to_path_buf());
    }

    let win = builder.build().map_err(|e| {
        let msg = format!("创建悬浮小地图窗口失败: {e}");
        log::error!("{}", msg);
        msg
    })?;
    // 建窗期间主窗口可能已被销毁：二次检查，避免留下孤儿 WebView 阻止进程退出。
    if state.exiting() {
        let _ = win.destroy();
        return Err("应用正在退出，已撤销新建的悬浮小地图窗口".into());
    }
    apply_window_appearance(&win, &window_mode, edit_mode, allow_capture);

    let app_cb = app.clone();
    let state_cb = Arc::clone(state);
    let win_cb = win.clone();
    win.on_window_event(move |event| {
        if let tauri::WindowEvent::CloseRequested { api, .. } = event {
            // 仅隐藏窗口而不销毁 WebView，保证后台定位照常运行且可瞬时重开。
            api.prevent_close();
            let is_win = {
                let mut guard = state_cb.settings();
                guard.pinned_open = false;
                guard.edit_mode = false;
                guard.window_mode == "windowed"
            };
            if !is_win {
                let _ = win_cb.set_ignore_cursor_events(true);
            }
            let _ = win_cb.hide();
            let _ = app_cb.emit_to("main", "minimap:visibility", false);
            let _ = app_cb.emit_to("main", "minimap:edit-mode", false);
        }
    });
    Ok(win)
}

/// A killed scanner cannot publish its final snapshot. Allow time for stitching,
/// but never bring back a stale progress window on the next application start.
fn scan_deadline(snapshot: &mut Value, now: SystemTime) -> Option<SystemTime> {
    if snapshot["task_name"] != "island_map" || !snapshot["scan"].is_object() {
        return None;
    }
    let updated = snapshot["updated_at_ms"].as_u64().unwrap_or_default();
    if snapshot["active"] != true {
        // Give a visible overlay time to show the outcome. Never reactivate
        // a completed scan, reopen a dismissed window or change the saved file.
        let until = SystemTime::UNIX_EPOCH
            .checked_add(Duration::from_millis(updated))?
            .checked_add(Duration::from_secs(6))?;
        let recent = matches!(snapshot["phase"].as_str(), Some("failed" | "ready"))
            && until > now && until.duration_since(now).ok()? <= Duration::from_secs(6);
        snapshot["scan"]["show_result"] = json!(recent);
        return recent.then_some(until);
    }
    let limit = Duration::from_secs(120);
    if let Some(stamp) = SystemTime::UNIX_EPOCH.checked_add(Duration::from_millis(updated)) {
        if let Some(deadline) = stamp.checked_add(limit) {
            if deadline > now && stamp.duration_since(now).unwrap_or_default() < limit {
                return Some(deadline);
            }
        }
    }
    snapshot["active"] = json!(false);
    snapshot["phase"] = json!("interrupted");
    None
}

#[derive(Debug, PartialEq, Eq)]
enum AutoWindow {
    Keep,
    Show,
    Hide,
    Release,
}

fn auto_window(
    settings: &MinimapInner, active: bool, visible: bool, already_shown: bool,
) -> AutoWindow {
    if active {
        if settings.auto_show && !visible && !already_shown {
            return AutoWindow::Show;
        }
    } else if !settings.pinned_open && !settings.edit_mode {
        // A hidden transparent WebView2 may not resume compositing even
        // when its native window reports visible. Give each automatic
        // session its own surface. Rust retains geometry and capture policy.
        if settings.window_mode == "overlay" && (visible || already_shown) {
            return AutoWindow::Release;
        }
        if visible {
            return AutoWindow::Hide;
        }
    }
    AutoWindow::Keep
}

/// 启动全局唯一的轻量状态文件轮询协程（~100ms 仅检查 `modified + len`，空闲关闭零读盘）。
pub fn ensure_watcher_started(app: &AppHandle, state: &Arc<MinimapState>) {
    if !state.start_watcher() {
        return;
    }
    let app_h = app.clone();
    let st = Arc::clone(state);
    tauri::async_runtime::spawn(async move {
        let mut last_sig: Option<(Option<SystemTime>, u64)> = None;
        let mut scan_until: Option<SystemTime> = None;
        let mut shown_task: Option<String> = None;
        let mut last_err_log: Option<Instant> = None;
        let warn_throttled = |slot: &mut Option<Instant>, msg: String| {
            let now = Instant::now();
            if slot.is_none_or(|prev| now.duration_since(prev) >= Duration::from_secs(30)) {
                *slot = Some(now);
                log::warn!("{}", msg);
            }
        };
        loop {
            tokio::time::sleep(Duration::from_millis(100)).await;
            if st.exiting() {
                break;
            }
            let visible = app_h.get_webview_window(MINIMAP_WINDOW_LABEL).and_then(|w| w.is_visible().ok()).unwrap_or(false);
            if !visible && shown_task.is_none() && !st.settings().auto_show {
                continue;
            }
            let Ok(path) = state_json_path() else { continue };
            if st.take_rescan() {
                last_sig = None;
            }
            let sig = std::fs::metadata(&path).ok().map(|m| (m.modified().ok(), m.len()));
            let now = SystemTime::now();
            let expired = scan_until.is_some_and(|until| now >= until);
            if last_sig == sig && !expired {
                continue;
            }
            let incoming = sig.and_then(|_| read_json_limited(&path).ok().flatten());
            if incoming.is_none() && !expired {
                continue;
            }
            let (snapshot, deadline) = st.updates().poll(incoming, now);
            scan_until = deadline;
            let Some(val) = snapshot else {
                last_sig = sig;
                continue;
            };
            let active = val.get("active").and_then(Value::as_bool).unwrap_or(false);
            let task_id = task_id(&val);
            let already_shown = shown_task.is_some() && (!active || task_id == shown_task.as_deref());
            let action = if visible && val["scan"]["show_result"] == true {
                AutoWindow::Keep
            } else {
                auto_window(&st.settings(), active, visible, already_shown)
            };
            let mut commit_sig = true;
            if action == AutoWindow::Show {
                match ensure_minimap_window(&app_h, &st, None) {
                    Ok(win) => {
                        let (window_mode, edit_mode, allow_capture) = {
                            let g = st.settings();
                            (g.window_mode.clone(), g.edit_mode, g.allow_capture)
                        };
                        if let Err(err) = win.show() {
                            commit_sig = false;
                            warn_throttled(&mut last_err_log, format!("自动弹出悬浮小地图 show 失败: {err}"));
                        } else {
                            apply_window_appearance(&win, &window_mode, edit_mode, allow_capture);
                            let _ = app_h.emit_to("main", "minimap:visibility", true);
                            log::info!(
                                "自动显示小地图 mode={window_mode} allow_capture={allow_capture} visible={:?} size={:?}",
                                win.is_visible().ok(), win.inner_size().ok(),
                            );
                        }
                    }
                    Err(err) => {
                        commit_sig = false;
                        warn_throttled(&mut last_err_log, format!("自动弹出悬浮小地图建窗失败: {err}"));
                    }
                }
            } else if matches!(action, AutoWindow::Hide | AutoWindow::Release) {
                if let Some(win) = app_h.get_webview_window(MINIMAP_WINDOW_LABEL) {
                    let result = if action == AutoWindow::Release { win.destroy() } else { win.hide() };
                    if let Err(err) = result {
                        commit_sig = false;
                        warn_throttled(&mut last_err_log, format!("小地图结束处理 {action:?} 失败: {err}"));
                    } else {
                        log::info!("小地图任务结束，自动处理 {action:?}");
                        let _ = app_h.emit_to("main", "minimap:visibility", false);
                    }
                }
            }
            if commit_sig {
                shown_task = if active && (visible || action == AutoWindow::Show || already_shown) {
                    task_id.map(str::to_owned)
                } else {
                    None
                };
                last_sig = sig;
            }
            let _ = app_h.emit_to(MINIMAP_WINDOW_LABEL, "minimap:state", &val);
        }
    });
}

/// 打开或显示悬浮小地图（`async fn` 避免 Tauri v2 Windows 同步 command 在主线程内建 WebView2 死锁）。
#[tauri::command]
pub async fn open_minimap_window(
    app: AppHandle, state: State<'_, Arc<MinimapState>>,
    x: Option<f64>, y: Option<f64>, width: Option<f64>, height: Option<f64>, edit_mode: Option<bool>,
    island_id: Option<String>,
) -> Result<WindowRect, String> {
    log::info!("open_minimap_window invoked (edit_mode={:?}, geom=({:?},{:?},{:?},{:?}))", edit_mode, x, y, width, height);
    ensure_watcher_started(&app, state.inner());
    let geom = match (x, y, width, height) {
        (None, None, None, None) => None,
        _ => Some(WindowRect { x: x.unwrap_or(f64::NAN), y: y.unwrap_or(f64::NAN), width: width.unwrap_or(DEFAULT_W), height: height.unwrap_or(DEFAULT_H) }),
    };
    let selected = island_id.as_deref().map(validate_island_id).transpose()?;
    if selected.is_some() {
        state.settings().preview_island = selected.clone();
    }
    let win = ensure_minimap_window(&app, state.inner(), geom)?;
    if let Some(id) = selected {
        let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:preview", id);
    }
    let (editing, window_mode, allow_capture) = {
        let mut g = state.settings();
        g.pinned_open = true;
        if let Some(em) = edit_mode { g.edit_mode = em; }
        (g.edit_mode, g.window_mode.clone(), g.allow_capture)
    };
    apply_window_appearance(&win, &window_mode, editing, allow_capture);
    win.show().map_err(|e| {
        let msg = format!("显示悬浮小地图失败: {e}");
        log::error!("{}", msg);
        msg
    })?;
    // 在 show() 之后再次复核外观与截屏亲和度，避免系统建窗首帧重置属性。
    apply_window_appearance(&win, &window_mode, editing, allow_capture);
    let _ = app.emit_to("main", "minimap:visibility", true);
    let _ = app.emit_to("main", "minimap:edit-mode", editing);
    let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:edit-mode", editing);
    let rect = state.settings().last_geom.unwrap_or(WindowRect { x: FALLBACK_MARGIN, y: FALLBACK_MARGIN, width: DEFAULT_W, height: DEFAULT_H });
    log::info!("悬浮小地图已显示: rect=({:.1}, {:.1}, {:.1}x{:.1}), mode={}, allow_capture={}, editing={}", rect.x, rect.y, rect.width, rect.height, window_mode, allow_capture, editing);
    Ok(rect)
}

#[tauri::command]
pub async fn close_minimap_window(app: AppHandle, state: State<'_, Arc<MinimapState>>) -> Result<(), String> {
    let is_win = {
        let mut g = state.settings();
        g.pinned_open = false;
        g.edit_mode = false;
        g.window_mode == "windowed"
    };
    if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
        if !is_win {
            let _ = win.set_ignore_cursor_events(true);
        }
        if let Err(err) = win.hide() {
            log::warn!("隐藏悬浮小地图失败: {}", err);
        }
    }
    let _ = app.emit_to("main", "minimap:visibility", false);
    let _ = app.emit_to("main", "minimap:edit-mode", false);
    let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:edit-mode", false);
    log::info!("悬浮小地图已隐藏");
    Ok(())
}

/// 主窗口真正销毁或应用退出时彻底销毁悬浮窗。
///
/// `close_minimap_window` 只隐藏窗口以保留后台状态；这里必须 `destroy()`，否则残留的
/// WebView 会让进程继续存活、托盘图标无法随主窗口消失，且「显示主窗口」因 main 已销毁而失效。
/// 「关闭时最小化到托盘」只 hide 主窗口、不触发 `Destroyed`，因此不会走到这里。
pub fn shutdown(app: &AppHandle) {
    if let Some(state) = app.try_state::<Arc<MinimapState>>() {
        state.begin_exit();
        {
            let mut g = state.settings();
            g.pinned_open = false;
            g.edit_mode = false;
        }
    }
    if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
        if let Err(err) = win.destroy() {
            log::warn!("退出时销毁悬浮小地图失败: {}", err);
        }
    }
}

/// 切换编辑/穿透态（`async fn` 避免首次按全局热键建窗时在 Windows 主线程死锁）。
#[tauri::command]
pub async fn set_minimap_edit_mode(app: AppHandle, state: State<'_, Arc<MinimapState>>, editing: bool) -> Result<bool, String> {
    log::info!("set_minimap_edit_mode invoked (editing={})", editing);
    if editing {
        ensure_watcher_started(&app, state.inner());
        let was_visible = app
            .get_webview_window(MINIMAP_WINDOW_LABEL)
            .and_then(|w| w.is_visible().ok())
            .unwrap_or(false);
        // 首次直接按全局热键进入编辑态时按持久化几何自动建窗并显示，避免静默无响应。
        let win = ensure_minimap_window(&app, state.inner(), None)?;
        let (window_mode, allow_capture) = {
            let mut g = state.settings();
            g.edit_mode = true;
            g.pinned_open = true;
            (g.window_mode.clone(), g.allow_capture)
        };
        apply_window_appearance(&win, &window_mode, true, allow_capture);
        win.show().map_err(|e| {
            let msg = format!("显示悬浮小地图失败: {e}");
            log::error!("{}", msg);
            msg
        })?;
        apply_window_appearance(&win, &window_mode, true, allow_capture);
        let _ = win.set_focus();
        if !was_visible {
            let _ = app.emit_to("main", "minimap:visibility", true);
        }
    } else {
        let (window_mode, allow_capture) = {
            let mut g = state.settings();
            g.edit_mode = false;
            (g.window_mode.clone(), g.allow_capture)
        };
        if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
            apply_window_appearance(&win, &window_mode, false, allow_capture);
        }
    }
    let _ = app.emit_to("main", "minimap:edit-mode", editing);
    let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:edit-mode", editing);
    Ok(editing)
}

#[tauri::command]
pub async fn set_minimap_window_mode(
    app: AppHandle,
    state: State<'_, Arc<MinimapState>>,
    window_mode: String,
) -> Result<String, String> {
    let mode = normalize_window_mode(&window_mode)?;
    let is_vis = app
        .get_webview_window(MINIMAP_WINDOW_LABEL)
        .and_then(|w| w.is_visible().ok())
        .unwrap_or(false);
    let (edit_mode, allow_capture, cfg) = {
        let mut g = state.settings();
        g.window_mode = mode.clone();
        if is_vis {
            g.pinned_open = true;
        }
        let cfg = json!({
            "opacity": g.opacity, "viewMode": g.view_mode, "zoom": g.zoom,
            "language": g.language, "windowMode": g.window_mode, "allowCapture": g.allow_capture,
        });
        (g.edit_mode, g.allow_capture, cfg)
    };
    if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
        apply_window_appearance(&win, &mode, edit_mode, allow_capture);
    }
    let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:config", cfg);
    let _ = app.emit_to("main", "minimap:prefs-changed", json!({ "windowMode": mode }));
    log::info!("小地图窗口模式已切换: {}", mode);
    Ok(mode)
}

#[tauri::command]
pub async fn set_minimap_allow_capture(
    app: AppHandle,
    state: State<'_, Arc<MinimapState>>,
    allow_capture: bool,
) -> Result<bool, String> {
    let (window_mode, edit_mode, cfg) = {
        let mut g = state.settings();
        g.allow_capture = allow_capture;
        let cfg = json!({
            "opacity": g.opacity, "viewMode": g.view_mode, "zoom": g.zoom,
            "language": g.language, "windowMode": g.window_mode, "allowCapture": g.allow_capture,
        });
        (g.window_mode.clone(), g.edit_mode, cfg)
    };
    if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
        apply_window_appearance(&win, &window_mode, edit_mode, allow_capture);
    }
    let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:config", cfg);
    let _ = app.emit_to("main", "minimap:prefs-changed", json!({ "allowCapture": allow_capture }));
    log::info!("小地图截屏允许状态已切换: {}", allow_capture);
    Ok(allow_capture)
}

#[tauri::command]
pub fn save_minimap_screenshot(data_url: String) -> Result<String, String> {
    let payload = validate_png_data_url(&data_url, MAX_PANO_BYTES as usize)?;
    let bytes = BASE64
        .decode(payload.as_bytes())
        .map_err(|e| format!("解码截图 Base64 失败: {e}"))?;
    if bytes.len() < 8 || bytes.len() > MAX_PANO_BYTES as usize || &bytes[..8] != b"\x89PNG\r\n\x1a\n" {
        return Err("截图数据不是合法的 PNG 文件或体积超限。".to_string());
    }
    let dir = get_app_data_dir()?.join("cache").join("runtime");
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建截图输出目录失败: {e}"))?;
    let unix_ms = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis();
    let out_path = dir.join(format!("minimap_capture_{unix_ms}.png"));
    write_atomic(&out_path, &bytes).map_err(|e| format!("原子写入截图失败: {e}"))?;
    let rendered = out_path.to_string_lossy().into_owned();
    log::info!("已保存小地图截图: {} ({} bytes)", rendered, bytes.len());
    Ok(rendered)
}

/// 同步主窗/子窗偏好与窗口几何到 Rust 权威状态，跨独立 WebView2 data_directory 共享并防事件乒乓。
#[tauri::command]
pub fn sync_minimap_settings(
    app: AppHandle,
    state: State<'_, Arc<MinimapState>>,
    settings: MinimapSyncedSettings,
    broadcast: Option<bool>,
) -> Result<(), String> {
    let (start_watcher, payload, appearance_update) = {
        let mut g = state.settings();
        let mut visual_changed = false;
        if let Some(enabled) = settings.auto_show {
            g.auto_show = enabled;
        }
        if settings.x.is_some() || settings.y.is_some() || settings.width.is_some() || settings.height.is_some() {
            let cur = g.last_geom.unwrap_or(WindowRect { x: f64::NAN, y: f64::NAN, width: DEFAULT_W, height: DEFAULT_H });
            g.last_geom = Some(WindowRect {
                x: settings.x.filter(|v| v.is_finite()).unwrap_or(cur.x),
                y: settings.y.filter(|v| v.is_finite()).unwrap_or(cur.y),
                width: settings.width.filter(|v| v.is_finite()).unwrap_or(cur.width).clamp(MIN_SIZE, MAX_SIZE),
                height: settings.height.filter(|v| v.is_finite()).unwrap_or(cur.height).clamp(MIN_SIZE, MAX_SIZE),
            });
        }
        if let Some(op) = settings.opacity.filter(|v| v.is_finite()).map(|v| v.clamp(0.30, 1.0)) {
            if (op - g.opacity).abs() > 1e-4 { g.opacity = op; visual_changed = true; }
        }
        if let Some(vm) = settings.view_mode.as_deref().filter(|m| *m == "follow" || *m == "overview") {
            if g.view_mode != vm { g.view_mode = vm.to_string(); visual_changed = true; }
        }
        if let Some(z) = settings.zoom.filter(|v| v.is_finite()).map(|v| v.clamp(0.75, 3.0)) {
            if (z - g.zoom).abs() > 1e-4 { g.zoom = z; visual_changed = true; }
        }
        if let Some(lang) = settings.language.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
            if g.language.as_deref() != Some(lang) { g.language = Some(lang.to_string()); visual_changed = true; }
        }
        let mut appearance_changed = false;
        if let Some(wm_raw) = settings.window_mode.as_deref() {
            if let Ok(wm) = normalize_window_mode(wm_raw) {
                if g.window_mode != wm { g.window_mode = wm; visual_changed = true; appearance_changed = true; }
            }
        }
        if let Some(ac) = settings.allow_capture {
            if g.allow_capture != ac { g.allow_capture = ac; visual_changed = true; appearance_changed = true; }
        }
        if let Some(bl_raw) = settings.base_layer.as_deref() {
            if let Ok(bl) = normalize_base_layer(bl_raw) {
                if g.base_layer != bl { g.base_layer = bl; visual_changed = true; }
            }
        }
        if let Some(st) = settings.show_trail {
            if g.show_trail != st { g.show_trail = st; visual_changed = true; }
        }
        let cfg = if broadcast.unwrap_or(true) && visual_changed {
            Some(json!({
                "opacity": g.opacity, "viewMode": g.view_mode, "zoom": g.zoom, "language": g.language,
                "windowMode": g.window_mode, "allowCapture": g.allow_capture,
                "baseLayer": g.base_layer, "showTrail": g.show_trail,
            }))
        } else {
            None
        };
        let app_tuple = if appearance_changed {
            Some((g.window_mode.clone(), g.edit_mode, g.allow_capture))
        } else {
            None
        };
        (g.auto_show, cfg, app_tuple)
    };
    if start_watcher {
        state.request_rescan();
        ensure_watcher_started(&app, state.inner());
    }
    if let Some((wm, em, ac)) = appearance_update {
        if let Some(win) = app.get_webview_window(MINIMAP_WINDOW_LABEL) {
            apply_window_appearance(&win, &wm, em, ac);
        }
    }
    if let Some(cfg) = payload {
        if app.get_webview_window(MINIMAP_WINDOW_LABEL).is_some() {
            let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:config", cfg);
        }
    }
    Ok(())
}

/// 供独立 WebView2 悬浮窗启动时主动拉取主窗同步的语言、外观与几何偏好，消除建窗事件竞态。
#[tauri::command]
pub fn get_minimap_settings(app: AppHandle, state: State<'_, Arc<MinimapState>>) -> MinimapSyncedSettings {
    let visible = app.get_webview_window(MINIMAP_WINDOW_LABEL)
        .and_then(|w| w.is_visible().ok()).unwrap_or(false);
    let g = state.settings();
    MinimapSyncedSettings {
        editing: Some(g.edit_mode),
        visible: Some(visible),
        preview_island: g.preview_island.clone(),
        auto_show: Some(g.auto_show),
        x: g.last_geom.map(|r| r.x).filter(|v| v.is_finite()),
        y: g.last_geom.map(|r| r.y).filter(|v| v.is_finite()),
        width: g.last_geom.map(|r| r.width).filter(|v| v.is_finite()),
        height: g.last_geom.map(|r| r.height).filter(|v| v.is_finite()),
        opacity: Some(g.opacity),
        view_mode: Some(g.view_mode.clone()),
        zoom: Some(g.zoom),
        language: g.language.clone(),
        window_mode: Some(g.window_mode.clone()),
        allow_capture: Some(g.allow_capture),
        base_layer: Some(g.base_layer.clone()),
        show_trail: Some(g.show_trail),
    }
}

#[tauri::command]
pub fn get_minimap_snapshot(state: State<'_, Arc<MinimapState>>) -> Result<Option<Value>, String> {
    let mut value = read_json_limited(&state_json_path()?)?;
    if let Some(snapshot) = &mut value {
        scan_deadline(snapshot, SystemTime::now());
        if !state.updates().accept(snapshot) {
            return Ok(None);
        }
    }
    Ok(value)
}

#[tauri::command]
pub fn list_cached_islands() -> Result<Vec<IslandSummary>, String> {
    let root = islands_root_dir()?;
    if !root.is_dir() {
        return Ok(Vec::new());
    }
    let mut items = Vec::new();
    for entry in std::fs::read_dir(&root).map_err(|e| format!("读取岛屿缓存目录失败: {e}"))?.flatten() {
        let dir = entry.path();
        if !dir.is_dir() { continue; }
        let Some(name) = dir.file_name().and_then(|n| n.to_str()) else { continue };
        if let Ok(item) = IslandSummary::load(name) {
            items.push(item);
        }
    }
    items.sort_by(|a, b| b.updated_at.cmp(&a.updated_at).then_with(|| a.island_id.cmp(&b.island_id)));
    Ok(items)
}

#[tauri::command]
pub async fn get_island_annotations(island_id: String, map_revision: String) -> Result<Value, String> {
    let dir = resolve_island_dir(&island_id)?;
    catalog::check_revision(&dir, &map_revision)?;
    let mut objects = read_json_limited(&dir.join("objects.json"))?.unwrap_or(Value::Null);
    let overrides = read_json_limited(&dir.join("user_overrides.json"))?.unwrap_or_else(default_overrides_value);
    catalog::check_revision(&dir, &map_revision)?;
    Ok(json!({ "trees": objects.get_mut("trees").map(Value::take), "overrides": overrides }))
}

fn read_island_image(dir: &Path, layer: &str, full_size: bool, revision: &str) -> Result<String, String> {
    catalog::check_revision(dir, revision)?;
    let (path, mime) = match layer {
        "scan" => {
            let preview = dir.join("pano_preview.jpg");
            let full = dir.join("pano_rect.png");
            let transparent = dir.join("pano_preview.png");
            if transparent.is_file() && !(full_size && full.is_file()) {
                (transparent, "image/png")
            } else if preview.is_file() && !(full_size && full.is_file()) {
                (preview, "image/jpeg")
            } else {
                (full, "image/png")
            }
        }
        "cache" => (dir.join("cache_terrain.png"), "image/png"),
        _ => return Err("未知的地图图层。".into()),
    };
    let meta = std::fs::metadata(&path).map_err(|e| format!("读取底图元信息失败: {e}"))?;
    if meta.len() == 0 || meta.len() > MAX_PANO_BYTES {
        return Err(format!("底图体积非法（上限 {} MiB）。", MAX_PANO_BYTES / (1024 * 1024)));
    }
    let bytes = std::fs::read(&path).map_err(|e| format!("读取底图失败: {e}"))?;
    catalog::check_revision(dir, revision)?;
    Ok(format!("data:{mime};base64,{}", BASE64.encode(bytes)))
}

#[tauri::command]
pub async fn get_island_image(
    island_id: String, map_revision: String, layer: String, full_size: bool,
) -> Result<String, String> {
    let dir = resolve_island_dir(&island_id)?;
    tauri::async_runtime::spawn_blocking(move || read_island_image(&dir, &layer, full_size, &map_revision))
        .await.map_err(|err| err.to_string())?
}

#[tauri::command]
pub fn clear_minimap_trail(app: AppHandle, state: State<'_, Arc<MinimapState>>) -> Result<(), String> {
    let path = state_json_path()?;
    let Some(mut val) = read_json_limited(&path)? else {
        return Ok(());
    };
    // 运行态下避免与 Python 12Hz 原子写竞争文件句柄；仅在空闲态落盘清空，运行态交由前端视图基线裁剪。
    if val.get("active").and_then(Value::as_bool).unwrap_or(false) {
        return Ok(());
    }
    if let Some(gps) = val.get_mut("gps").and_then(Value::as_object_mut) {
        gps.insert("predicted_trail".to_string(), json!([]));
        gps.insert("observed_fixes".to_string(), json!([]));
        let mut text = serde_json::to_string_pretty(&val).map_err(|e| format!("序列化快照失败: {e}"))?;
        text.push('\n');
        write_atomic(&path, text.as_bytes()).map_err(|e| format!("原子写入快照失败: {e}"))?;
        state.request_rescan();
        let _ = app.emit_to(MINIMAP_WINDOW_LABEL, "minimap:state", &val);
    }
    Ok(())
}

#[tauri::command]
pub fn save_minimap_overrides(
    app: AppHandle, state: State<'_, Arc<MinimapState>>, island_id: String, patch: MinimapOverridesPatch,
) -> Result<Value, String> {
    let dir = resolve_island_dir(&island_id)?;
    let path = dir.join("user_overrides.json");
    // Serialize the read/merge/replace operation for both webviews.
    let _writer = state.annotation_transaction();
    // The scanner holds the same OS lock only for the final revision check
    // and file swap. An edit made during image encoding wins over the scan.
    let cache = dir.parent().and_then(Path::parent).ok_or("MapChanged")?;
    let locks = cache.join("runtime").join("map-writers");
    std::fs::create_dir_all(&locks).map_err(|e| e.to_string())?;
    let publication = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(locks.join(format!("{island_id}.lock")))
        .map_err(|e| e.to_string())?;
    publication.try_lock().map_err(|_| "MapChanged".to_owned())?;
    let existing = read_json_limited(&path)?;
    let revision = existing.as_ref().and_then(|v| v["revision"].as_u64()).unwrap_or_default();
    let map = IslandSummary::load(&island_id)?;
    map.validate_edits(&patch, revision)?;
    let merged = merge_overrides_json(existing.as_ref(), &patch);
    if patch.tree_marks.is_some() {
        let objects = read_json_limited(&dir.join("objects.json"))?.unwrap_or_default();
        catalog::validate_tree_marks(&objects, existing.as_ref().unwrap_or(&Value::Null), &merged)?;
    }
    let mut payload = serde_json::to_string_pretty(&merged).map_err(|e| format!("序列化 overrides 失败: {e}"))?;
    payload.push('\n');
    catalog::check_revision(&dir, &map.map_revision)?;
    write_atomic(&path, payload.as_bytes()).map_err(|e| format!("原子写入 user_overrides.json 失败: {e}"))?;
    let _ = app.emit("minimap:overrides-updated", json!({ "island_id": island_id, "map_revision": map.map_revision, "overrides": merged }));
    Ok(merged)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn late_progress_and_results_cannot_replace_the_current_owner() {
        for first in ["scan", "gps"] {
            for second in ["scan", "gps"] {
                let update = |kind: &str, id: &str, time: u64, active: bool| {
                    let mut v = json!({"updated_at_ms": time, "active": active});
                    if kind == "scan" {
                        v["task_name"] = json!("island_map");
                        v["scan"] = json!({"id": id});
                    } else {
                        v["gps"] = json!({"run_id": id});
                    }
                    v
                };
                let mut owner = TaskUpdates::default();
                let a = update(first, "A", 10, true);
                let b = update(second, "B", 20, true);
                assert!(owner.accept(&a));
                assert!(owner.accept(&b));
                assert!(!owner.accept(&a));
                assert!(!owner.accept(&update(first, "A", 25, false)));
                assert!(owner.accept(&b));
                assert!(!owner.accept(&update(second, "B", 19, false)));
                let end = update(second, "B", 23, false);
                assert!(owner.accept(&end));
                assert!(owner.accept(&end)); // expiry is evaluated on the same snapshot
                assert!(!owner.accept(&update(second, "B", 24, true)));
                assert!(owner.accept(&update(first, "C", 26, true)));
                assert!(!owner.accept(&update(first, "A", 27, true)));
                assert!(!owner.accept(&update(second, "B", 28, false)));
                assert!(owner.accept(&update(first, "C", 29, false)));
            }
        }
    }

    #[test]
    fn a_late_writer_cannot_cancel_the_new_scans_expiry() {
        let now = SystemTime::UNIX_EPOCH + Duration::from_secs(200);
        for active in [true, false] {
            let mut tasks = TaskUpdates::default();
            let phase = if active { "stitching" } else { "ready" };
            let a = json!({"active":true,"updated_at_ms":199999,"gps":{"run_id":"A"}});
            let b = json!({"task_name":"island_map","active":active,"updated_at_ms":200000,
                "phase":phase,"scan":{"id":"B"}});
            let mut old = a.clone();
            old["active"] = json!(false);
            old["updated_at_ms"] = json!(200001);
            assert!(tasks.accept(&a));
            if !active {
                let mut start = b.clone();
                start["active"] = json!(true);
                assert!(tasks.accept(&start));
            }
            let (_, deadline) = tasks.poll(Some(b), now);
            let until = deadline.unwrap();
            assert_eq!(tasks.poll(Some(old), now), (None, Some(until)));
            let (last, next) = tasks.poll(None, until);
            let last = last.unwrap();
            assert_eq!(task_id(&last), Some("B"));
            assert_eq!(last["active"], false);
            assert_ne!(last["scan"]["show_result"], true);
            assert!(next.is_none());
            assert_eq!(tasks.poll(None, until), (None, None));
        }
    }

    #[test]
    fn default_overlay_enables_capture_protection() {
        let inner = MinimapInner::default();
        assert_eq!(inner.window_mode, "overlay");
        assert!(!inner.allow_capture);
    }

    #[test]
    fn automatic_overlay_releases_between_navigation_and_scan_but_keeps_user_windows() {
        for allow_capture in [true, false] {
            let mut g = MinimapInner { auto_show: true, allow_capture, ..Default::default() };
            for _ in ["first route", "second route", "scan"] {
                assert_eq!(auto_window(&g, true, false, false), AutoWindow::Show);
                assert_eq!(auto_window(&g, true, true, true), AutoWindow::Keep);
                assert_eq!(auto_window(&g, true, false, true), AutoWindow::Keep);
                assert_eq!(auto_window(&g, false, true, true), AutoWindow::Release);
                assert_eq!(auto_window(&g, false, false, true), AutoWindow::Release);
            }
            g.pinned_open = true;
            assert_eq!(auto_window(&g, false, true, true), AutoWindow::Keep);
            g.pinned_open = false;
            g.edit_mode = true;
            assert_eq!(auto_window(&g, false, true, true), AutoWindow::Keep);
            g.edit_mode = false;
            g.window_mode = "windowed".into();
            assert_eq!(auto_window(&g, false, true, true), AutoWindow::Hide);
            g.auto_show = false;
            assert_eq!(auto_window(&g, true, false, false), AutoWindow::Keep);
        }
    }

    #[test]
    fn a_scan_result_is_ephemeral_and_never_marks_the_task_active() {
        let now = SystemTime::UNIX_EPOCH + Duration::from_secs(200);
        for phase in ["ready", "failed"] {
            let mut result = json!({"task_name":"island_map","active":false,"phase":phase,
                                    "updated_at_ms":200000,"scan":{"id":"build"}});
            let until = scan_deadline(&mut result, now).unwrap();
            assert_eq!(until, now + Duration::from_secs(6));
            assert_eq!(result["active"], false);
            assert_eq!(result["scan"]["show_result"], true);
            assert_eq!(scan_deadline(&mut result, until), None);
            assert_eq!(result["scan"]["show_result"], false);
            assert_eq!(result["phase"], phase);
        }
    }

    #[test]
    fn stale_build_expires_without_expiring_a_route_or_ready_map() {
        let now = SystemTime::UNIX_EPOCH + Duration::from_secs(200);
        let mut build = json!({"task_name":"island_map","active":true,"phase":"stitching",
                               "updated_at_ms":200000,"scan":{"id":"scan1"}});
        let deadline = scan_deadline(&mut build, now).unwrap();
        assert_eq!(build["active"], true);
        assert_eq!(scan_deadline(&mut build, deadline), None);
        assert_eq!(build["active"], false);
        assert_eq!(build["phase"], "interrupted");
        for mut status in [json!({"task_name":"nav","active":true}),
                           json!({"task_name":"island_map","active":false,"phase":"ready"})] {
            let original = status.clone();
            assert_eq!(scan_deadline(&mut status, deadline), None);
            assert_eq!(status, original);
        }
    }
}
