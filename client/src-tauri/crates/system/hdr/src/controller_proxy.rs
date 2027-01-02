//! Maa 截图和共享内存订阅共用宿主的 WGC 采集服务。
//!
//! 关键设计：
//! 1. **零编解码**：直接使用 `MaaImageBufferSetRawData(..., CV_8UC3=16)`（SDR / HDR 帧池）与
//!    `MaaImageBufferGetRawData -> SetRawData`（回退路径），绕过高层 `CustomControllerCallback` 的强制 PNG 编解码；
//! 2. **零二次缩放**：内层 `inner: Win32Controller` 强制启用 `set_screenshot_use_raw_size(true)`（原生 1:1 客户区坐标），
//!    仅在外层 `CustomController` 设置 `set_screenshot_target_short_side(display_short_side)`；
//! 3. **零内存泄漏 / 零 UAF**：`HdrControllerHandle::drop` 严格按
//!    `ClearSinks -> MaaControllerDestroy -> 释放 sink 回调 -> drop(Box::from_raw(ctx_ptr))` 顺序释放；
//! 4. **零 FFI panic UB**：所有 `extern "C"` trampoline 均用 `catch_unwind` 兜底。

use super::display::{query_window_hdr_info, window_monitor_handle, MonitorHdrInfo};
use super::stream::{FrameServer, Reply};
use super::wgc_capture::{CaptureError, WgcCapturer};
use super::{compute_exposure_scale, global_config, HdrCaptureMode};
use maa_framework::common::Win32ScreencapMethod;
use maa_framework::controller::Controller;
use maa_framework::sys;
use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant};

const CV_8UC3: i32 = 16;
const HDR_QUERY_INTERVAL: Duration = Duration::from_secs(1);
const TRANSIENT_RESET_THRESHOLD: u32 = 5;
const DEVICE_LOST_COOLDOWN: Duration = Duration::from_secs(5);
const FATAL_BACKOFF_FIRST: Duration = Duration::from_secs(30);
const FATAL_BACKOFF_SECOND: Duration = Duration::from_secs(60);
const WARN_LOG_INTERVAL: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ErrorKind {
    Transient,
    WindowUnavailable,
    DeviceLost,
    Fatal,
}

impl From<&CaptureError> for ErrorKind {
    fn from(err: &CaptureError) -> Self {
        match err {
            CaptureError::Transient(_) => Self::Transient,
            CaptureError::WindowUnavailable(_) => Self::WindowUnavailable,
            CaptureError::DeviceLost(_) => Self::DeviceLost,
            CaptureError::Fatal(_) => Self::Fatal,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct FailureDecision {
    drop_capturer: bool,
    summary: &'static str,
}

/// 按错误类型分流的退避状态机：
/// - `Transient` 保留帧池仅本帧回退 8-bit，连续 >=5 次后释放重建；
/// - `WindowUnavailable` 立即释放帧池且不进长退避；
/// - `DeviceLost` 释放帧池并冷却 5s；
/// - `Fatal` 释放帧池并指数退避（30s -> 60s -> 暂停，直至 HDR 模式或显示器 HMONITOR 变更）。
#[derive(Debug, Default)]
struct ErrorBackoffState {
    transient_streak: u32,
    fatal_failures: u32,
    fatal_paused: bool,
    cooldown_until: Option<Instant>,
    last_mode: Option<HdrCaptureMode>,
    last_monitor: Option<isize>,
}

impl ErrorBackoffState {
    fn sync_context(&mut self, mode: HdrCaptureMode, monitor_handle: isize) -> bool {
        let changed = self.last_mode.is_some_and(|m| m != mode)
            || self.last_monitor.is_some_and(|h| h != monitor_handle);
        self.last_mode = Some(mode);
        self.last_monitor = Some(monitor_handle);
        if changed {
            let was_paused_or_backing_off =
                self.fatal_paused || self.fatal_failures > 0 || self.cooldown_until.is_some();
            self.transient_streak = 0;
            self.fatal_failures = 0;
            self.fatal_paused = false;
            self.cooldown_until = None;
            return was_paused_or_backing_off;
        }
        false
    }

    fn is_blocked(&self, now: Instant) -> bool {
        self.fatal_paused || self.cooldown_until.is_some_and(|until| now < until)
    }

    fn on_success(&mut self) {
        self.transient_streak = 0;
        self.fatal_failures = 0;
        self.fatal_paused = false;
        self.cooldown_until = None;
    }

    fn on_failure(&mut self, kind: ErrorKind, now: Instant) -> FailureDecision {
        match kind {
            ErrorKind::Transient => {
                self.transient_streak = self.transient_streak.saturating_add(1);
                if self.transient_streak >= TRANSIENT_RESET_THRESHOLD {
                    self.transient_streak = 0;
                    FailureDecision {
                        drop_capturer: true,
                        summary: "连续瞬态失败达到 5 次，已释放帧池待下帧重建",
                    }
                } else {
                    FailureDecision {
                        drop_capturer: false,
                        summary: "保留帧池，仅本帧回退 8-bit",
                    }
                }
            }
            ErrorKind::WindowUnavailable => {
                self.transient_streak = 0;
                self.cooldown_until = None;
                FailureDecision {
                    drop_capturer: true,
                    summary: "窗口暂不可用，已释放帧池（无长退避）",
                }
            }
            ErrorKind::DeviceLost => {
                self.transient_streak = 0;
                self.cooldown_until = Some(now + DEVICE_LOST_COOLDOWN);
                FailureDecision {
                    drop_capturer: true,
                    summary: "D3D11 设备丢失，已释放帧池（冷却 5s）",
                }
            }
            ErrorKind::Fatal => {
                self.transient_streak = 0;
                self.fatal_failures = self.fatal_failures.saturating_add(1);
                match self.fatal_failures {
                    1 => {
                        self.cooldown_until = Some(now + FATAL_BACKOFF_FIRST);
                        FailureDecision {
                            drop_capturer: true,
                            summary: "致命错误，已释放帧池（退避 30s）",
                        }
                    }
                    2 => {
                        self.cooldown_until = Some(now + FATAL_BACKOFF_SECOND);
                        FailureDecision {
                            drop_capturer: true,
                            summary: "连续致命错误，已释放帧池（退避 60s）",
                        }
                    }
                    _ => {
                        self.fatal_paused = true;
                        self.cooldown_until = None;
                        FailureDecision {
                            drop_capturer: true,
                            summary: "连续致命错误，已暂停 WGC 直到 HDR 模式或显示器变更",
                        }
                    }
                }
            }
        }
    }
}

/// Display metadata stays available even while the capture thread waits for a frame.
pub(super) struct DisplayState {
    hwnd: u64,
    last_info: Mutex<MonitorHdrInfo>,
    hdr_tonemap_active: AtomicBool,
}

impl DisplayState {
    fn new(hwnd: u64, init_info: MonitorHdrInfo) -> Self {
        Self {
            hwnd,
            last_info: Mutex::new(init_info),
            hdr_tonemap_active: AtomicBool::new(false),
        }
    }
    fn read_info(&self) -> MonitorHdrInfo {
        self.last_info
            .lock()
            .ok()
            .map(|g| *g)
            .unwrap_or_else(|| MonitorHdrInfo::fallback_sdr(0))
    }

    fn publish_info(&self, info: MonitorHdrInfo) {
        if let Ok(mut g) = self.last_info.lock() {
            *g = info;
        }
    }

    fn refresh_hdr_info(&self, st: &mut CaptureState) -> MonitorHdrInfo {
        let now = Instant::now();
        let cur_mon = window_monitor_handle(self.hwnd as isize);
        let stale = match st.last_info_at {
            None => true,
            Some(t) => {
                now.duration_since(t) >= HDR_QUERY_INTERVAL
                    || cur_mon != st.cached_info.monitor_handle
            }
        };
        if stale {
            let info = query_window_hdr_info(self.hwnd as isize);
            if st.last_info_at.is_some()
                && (info.is_hdr != st.cached_info.is_hdr
                    || info.monitor_handle != st.cached_info.monitor_handle
                    || (info.white_nits - st.cached_info.white_nits).abs() > 1.0)
            {
                log::info!(
                    "HDR 显示器状态更新: hwnd=0x{:X}, is_hdr={}, acm_only={}, white_nits={:.1}",
                    self.hwnd,
                    info.is_hdr,
                    info.is_acm_only,
                    info.white_nits
                );
            }
            st.cached_info = info;
            st.last_info_at = Some(now);
            self.publish_info(info);
        }
        st.cached_info
    }

    fn warn_throttled(st: &mut CaptureState, summary: &str, msg: &str) {
        let now = Instant::now();
        let should_log = st
            .last_warn_at
            .is_none_or(|t| now.duration_since(t) >= WARN_LOG_INTERVAL);
        if should_log {
            st.last_warn_at = Some(now);
            log::warn!("HDR WGC 采集异常（{summary}）: {msg}");
        }
    }

    fn capture<T>(
        &self,
        st: &mut CaptureState,
        frame_pool: bool,
        mut read: impl FnMut(&mut WgcCapturer, f32) -> Result<T, CaptureError>,
    ) -> Option<T> {
        let mode = global_config().mode();
        let info = self.refresh_hdr_info(st);
        st.backoff.sync_context(mode, info.monitor_handle);
        let tonemap = mode.needs_tonemap(info.is_hdr);
        if st
            .capturer
            .as_ref()
            .is_some_and(|cap| cap.is_sdr() == tonemap)
        {
            st.capturer = None;
        }
        if (!tonemap && !frame_pool) || st.backoff.is_blocked(Instant::now()) {
            self.hdr_tonemap_active.store(false, Ordering::Relaxed);
            return None;
        }
        let exposure = compute_exposure_scale(info.white_nits, global_config().brightness());
        let result = read_with_recovery(
            &mut st.capturer,
            frame_pool,
            || WgcCapturer::new(self.hwnd as isize, !tonemap),
            |cap| read(cap, exposure),
        );
        self.hdr_tonemap_active
            .store(tonemap && result.is_ok(), Ordering::Relaxed);
        match result {
            Ok(value) => {
                st.backoff.on_success();
                Some(value)
            }
            Err(err) => {
                let decision = st.backoff.on_failure(ErrorKind::from(&err), Instant::now());
                if decision.drop_capturer {
                    st.capturer = None;
                }
                Self::warn_throttled(st, decision.summary, &err.to_string());
                None
            }
        }
    }
}

// FramePool has no second capture backend. Replace a lost device once in
// the same request before applying the normal cooldown to repeated failures.
// A quiet subscription is a successful read and never triggers a rebuild.
fn read_with_recovery<C, T>(
    current: &mut Option<C>,
    frame_pool: bool,
    mut open: impl FnMut() -> Result<C, CaptureError>,
    mut read: impl FnMut(&mut C) -> Result<T, CaptureError>,
) -> Result<T, CaptureError> {
    if current.is_none() {
        *current = Some(open()?);
    }
    match read(current.as_mut().expect("initialized")) {
        Err(CaptureError::DeviceLost(_)) if frame_pool => {
            *current = None;
            let replacement = current.insert(open()?);
            read(replacement)
        }
        result => result,
    }
}

pub(super) struct CaptureState {
    status: Arc<DisplayState>,
    frame_pool: bool,
    capturer: Option<WgcCapturer>,
    cached_info: MonitorHdrInfo,
    last_info_at: Option<Instant>,
    backoff: ErrorBackoffState,
    last_warn_at: Option<Instant>,
}

impl CaptureState {
    pub fn new(status: Arc<DisplayState>, frame_pool: bool) -> Self {
        Self {
            cached_info: status.read_info(),
            status,
            frame_pool,
            capturer: None,
            last_info_at: None,
            backoff: ErrorBackoffState::default(),
            last_warn_at: None,
        }
    }
    pub fn snapshot(&mut self, pixels: &mut Vec<u8>) -> Option<(u32, u32)> {
        self.status
            .clone()
            .capture(self, self.frame_pool, |cap, exposure| {
                cap.capture_bgr(exposure, pixels)
            })
    }
    pub fn next(
        &mut self,
        size: super::wgc_capture::StreamSize,
        after: i64,
        pixels: &mut [u8],
    ) -> Reply {
        match self.status.clone().capture(self, true, |cap, exposure| {
            cap.next_bgr(size, after, exposure, pixels)
        }) {
            Some(Some(stamp)) => Reply::Frame(stamp),
            Some(None) => Reply::Quiet,
            None => Reply::Disconnected,
        }
    }
}

pub(super) struct ProxyContext {
    screencap_method: u64,
    pub(super) inner: Controller,
    state: Arc<DisplayState>,
    server: FrameServer,
}

impl ProxyContext {
    pub(super) fn new(inner: Controller, hwnd: u64, screencap_method: u64) -> Result<Self, String> {
        let state = Arc::new(DisplayState::new(
            hwnd,
            query_window_hdr_info(hwnd as isize),
        ));
        let server = FrameServer::start(
            state.clone(),
            screencap_method == Win32ScreencapMethod::FRAME_POOL.bits(),
        )
        .map_err(|e| format!("WGC capture service: {e}"))?;
        // Validate the selected backend before publishing it. The input-only
        // inner controller cannot serve as a fallback for a broken WGC session.
        if server.name.is_some() && !server.snapshot(|_, _| true) {
            return Err("WGC failed to capture the initial frame".into());
        }
        Ok(Self {
            inner,
            screencap_method,
            state,
            server,
        })
    }

    pub(super) fn input_only(&self) -> bool {
        self.server.name.is_some()
    }

    pub(super) fn screencap_into(&self, out_buf: *mut sys::MaaImageBuffer) -> bool {
        if out_buf.is_null() {
            return false;
        }
        self.server.snapshot(|(w, h), pixels| {
            // SAFETY: the caller supplied a live Maa buffer. Maa copies the
            // packed image while the snapshot consumer owns the allocation.
            pixels.len() == w as usize * h as usize * 3
                && unsafe {
                    sys::MaaImageBufferSetRawData(
                        out_buf,
                        pixels.as_ptr() as *mut c_void,
                        w as i32,
                        h as i32,
                        CV_8UC3,
                    ) != 0
                }
        }) || (!self.input_only() && self.screencap_inner_raw(out_buf))
    }

    /// 零 PNG 编解码透传内层原生 `Win32Controller` 截屏裸像素。
    fn screencap_inner_raw(&self, out_buf: *mut sys::MaaImageBuffer) -> bool {
        let Ok(id) = self.inner.post_screencap() else {
            return false;
        };
        if !self.inner.wait(id).succeeded() {
            return false;
        }
        let Ok(img) = self.inner.cached_image() else {
            return false;
        };
        unsafe {
            let ptr = sys::MaaImageBufferGetRawData(img.as_ptr());
            let w = sys::MaaImageBufferWidth(img.as_ptr());
            let h = sys::MaaImageBufferHeight(img.as_ptr());
            let ty = sys::MaaImageBufferType(img.as_ptr());
            if ptr.is_null() || w <= 0 || h <= 0 {
                return false;
            }
            sys::MaaImageBufferSetRawData(out_buf, ptr, w, h, ty) != 0
        }
    }

    pub(super) fn build_info_json(&self) -> String {
        let mode = global_config().mode();
        let brightness = global_config().brightness();
        let info = self.state.read_info();
        // `MaaControllerGetInfo` 会将 `type` 覆写为 `"custom"`，因此务必保留整数 `hwnd` 与 `screencap_method`。
        serde_json::json!({
            "hwnd": self.state.hwnd,
            "frame_stream": self.server.name,
            "screencap_method": self.screencap_method,
            "hdr_mode": mode.as_str(),
            "hdr_tonemap": self.state.hdr_tonemap_active.load(Ordering::Relaxed),
            "hdr_monitor_active": info.is_hdr,
            "hdr_white_nits": info.white_nits,
            "hdr_brightness": brightness,
            "hdr_acm_only": info.is_acm_only,
        })
        .to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quiet_stream_keeps_snapshot_and_device_loss_replaces_it_once() {
        let mut source = Some(1);
        let mut opens = 0;
        let mut open = || {
            opens += 1;
            Ok(opens + 1)
        };
        let quiet = read_with_recovery(&mut source, true, &mut open, |_| Ok(None::<i64>));
        assert_eq!(quiet.unwrap(), None);
        assert_eq!(
            read_with_recovery(&mut source, true, &mut open, |s| Ok(*s)).unwrap(),
            1
        );
        let lost = || CaptureError::DeviceLost("test".into());
        let frame = read_with_recovery(&mut source, true, &mut open, |s| {
            if *s == 1 {
                Err(lost())
            } else {
                Ok(*s)
            }
        });
        assert_eq!(frame.unwrap(), 2);
        assert_eq!(
            read_with_recovery(&mut source, true, &mut open, |s| Ok(*s)).unwrap(),
            2
        );
        assert!(
            read_with_recovery(&mut source, true, &mut open, |_| Err::<(), _>(lost())).is_err()
        );
        assert_eq!(opens, 2);
    }

    #[test]
    fn transient_keeps_capturer_until_threshold_and_resets_on_success() {
        let mut st = ErrorBackoffState::default();
        let t0 = Instant::now();
        st.sync_context(HdrCaptureMode::Auto, 100);

        for i in 1..TRANSIENT_RESET_THRESHOLD {
            let d = st.on_failure(ErrorKind::Transient, t0);
            assert!(!d.drop_capturer, "transient #{i} should keep capturer");
            assert!(!st.is_blocked(t0));
        }
        // 第 5 次连续瞬态失败释放重建，无长退避
        let d5 = st.on_failure(ErrorKind::Transient, t0);
        assert!(d5.drop_capturer);
        assert!(!st.is_blocked(t0));

        // 成功后清零计数
        assert!(!st.on_failure(ErrorKind::Transient, t0).drop_capturer);
        assert!(!st.on_failure(ErrorKind::Transient, t0).drop_capturer);
        st.on_success();
        for _ in 1..TRANSIENT_RESET_THRESHOLD {
            assert!(!st.on_failure(ErrorKind::Transient, t0).drop_capturer);
        }
    }

    #[test]
    fn window_unavailable_has_no_cooldown_and_device_lost_waits_5s() {
        let mut st = ErrorBackoffState::default();
        let t0 = Instant::now();
        st.sync_context(HdrCaptureMode::Auto, 100);

        let d_unavail = st.on_failure(ErrorKind::WindowUnavailable, t0);
        assert!(d_unavail.drop_capturer);
        assert!(!st.is_blocked(t0));

        let d_lost = st.on_failure(ErrorKind::DeviceLost, t0);
        assert!(d_lost.drop_capturer);
        assert!(st.is_blocked(t0 + Duration::from_secs(4)));
        assert!(!st.is_blocked(t0 + Duration::from_secs(5)));
    }

    #[test]
    fn fatal_exponential_backoff_pauses_and_resets_on_mode_or_monitor_change() {
        let mut st = ErrorBackoffState::default();
        let t0 = Instant::now();
        st.sync_context(HdrCaptureMode::Auto, 100);

        // 第 1 次 Fatal: 30s
        assert!(st.on_failure(ErrorKind::Fatal, t0).drop_capturer);
        assert!(st.is_blocked(t0 + Duration::from_secs(29)));
        assert!(!st.is_blocked(t0 + Duration::from_secs(30)));

        // 第 2 次 Fatal: 60s
        let t1 = t0 + Duration::from_secs(30);
        assert!(st.on_failure(ErrorKind::Fatal, t1).drop_capturer);
        assert!(st.is_blocked(t1 + Duration::from_secs(59)));
        assert!(!st.is_blocked(t1 + Duration::from_secs(60)));

        // 第 3 次 Fatal: 暂停直至模式或显示器变更
        let t2 = t1 + Duration::from_secs(60);
        assert!(st.on_failure(ErrorKind::Fatal, t2).drop_capturer);
        assert!(st.fatal_paused);
        assert!(st.is_blocked(t2 + Duration::from_secs(3600)));

        // 同模式同显示器不复位
        assert!(!st.sync_context(HdrCaptureMode::Auto, 100));
        assert!(st.is_blocked(t2 + Duration::from_secs(3600)));

        // 切换 HDR 模式立即复位
        assert!(st.sync_context(HdrCaptureMode::Force, 100));
        assert!(!st.fatal_paused);
        assert!(!st.is_blocked(t2));

        // 再次触发暂停后，切换显示器 HMONITOR 立即复位
        for _ in 0..3 {
            st.on_failure(ErrorKind::Fatal, t2);
        }
        assert!(st.fatal_paused);
        assert!(st.sync_context(HdrCaptureMode::Force, 200));
        assert!(!st.fatal_paused);
        assert!(!st.is_blocked(t2));
    }

    #[test]
    fn display_info_is_available_while_worker_waits() {
        let init = MonitorHdrInfo {
            monitor_handle: 42,
            is_hdr: true,
            is_acm_only: false,
            white_nits: 240.0,
        };
        let hub = Arc::new(DisplayState::new(0, init));
        let _server = FrameServer::start(hub.clone(), true).unwrap();

        let hub_reader = Arc::clone(&hub);
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let info = hub_reader.read_info();
            let _ = tx.send(info);
        });
        let got = rx
            .recv_timeout(Duration::from_millis(500))
            .expect("read_info 不应被 capture 锁阻塞");
        assert_eq!(got.monitor_handle, 42);
        assert!(got.is_hdr);
        assert!((got.white_nits - 240.0).abs() < 1e-4);
    }
}
