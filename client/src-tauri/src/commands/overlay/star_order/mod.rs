//! Desktop-only clock. No frame capture, agent, game input or order inspection.
mod chime;

use std::sync::{
    atomic::{AtomicBool, Ordering},
    Mutex,
};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{async_runtime::JoinHandle, AppHandle, Emitter, Manager, WebviewWindow};

static TIMER: Mutex<Option<JoinHandle<()>>> = Mutex::new(None);
static MUTED: AtomicBool = AtomicBool::new(false);
const HOUR: u64 = 3600;
const BELL_LABEL: &str = "star-order-bell";

fn now() -> Duration {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
}

fn next_delay(t: Duration) -> Duration {
    // Recheck the wall clock after sleep, without polling the game.
    (Duration::from_secs((t.as_secs() / HOUR + 1) * HOUR) - t).min(Duration::from_secs(60))
}

fn take_hour(previous: &mut u64, t: Duration) -> Option<u64> {
    let hour = t.as_secs() / HOUR;
    if hour <= *previous {
        return None;
    }
    *previous = hour;
    // Do not replay stale alerts after a long machine sleep.
    (t.as_secs() % HOUR < 60).then_some(hour)
}

#[tauri::command]
pub(crate) fn sync_star_order_reminder(window: WebviewWindow, enabled: bool, muted: bool) {
    if window.label() != "main" || !cfg!(windows) {
        return;
    }
    MUTED.store(muted, Ordering::Relaxed);
    if !enabled {
        stop_timer();
        return;
    }
    let mut timer = TIMER.lock().unwrap_or_else(|e| e.into_inner());
    timer.get_or_insert_with(|| tauri::async_runtime::spawn(schedule(window.app_handle().clone())));
}

fn stop_timer() {
    let worker = TIMER.lock().unwrap_or_else(|e| e.into_inner()).take();
    if let Some(worker) = worker {
        worker.abort();
    }
}

pub(super) fn close(app: &AppHandle) {
    stop_timer();
    // On shutdown the runtime may stop before the cancelled task drops its Bell.
    if let Some(window) = app.get_webview_window(BELL_LABEL) {
        let _ = window.destroy();
    }
}

async fn schedule(app: AppHandle) {
    let mut previous = now().as_secs() / HOUR;
    loop {
        tokio::time::sleep(next_delay(now())).await;
        let Some(hour) = take_hour(&mut previous, now()) else {
            continue;
        };
        let _ = app.emit_to("main", "star-order-hour", hour);
        #[cfg(windows)]
        let bell = match show_bell(&app).await {
            Ok(bell) => bell,
            Err(err) => {
                log::warn!("Star order bell: {err}");
                None
            }
        };
        if !MUTED.load(Ordering::Relaxed) {
            tauri::async_runtime::spawn_blocking(|| {
                if let Err(err) = chime::play(70) {
                    log::warn!("Star order chime: {err}");
                }
            });
        }
        #[cfg(windows)]
        if let Some(bell) = bell {
            if let Err(err) = follow_game(bell).await {
                log::warn!("Star order bell: {err}");
            }
        }
    }
}

// The top-left game HUD scales with the shorter edge of its 16:9 reference
// viewport. Keep (197, 43) anchored to the left, even on an ultrawide display.
#[cfg(any(windows, test))]
fn bell_rect(area: super::ScreenRect) -> (i32, i32, u32) {
    let scale = (area.width() as f64 / 1280.).min(area.height() as f64 / 720.);
    let size = (36. * scale).round().clamp(20., 96.) as u32;
    (
        area.left + (197. * scale).round() as i32 - size as i32 / 2,
        area.top + (43. * scale).round() as i32 - size as i32 / 2,
        size,
    )
}

#[cfg(windows)]
struct Bell {
    window: WebviewWindow,
    placed: Option<(i32, i32, u32)>,
}

#[cfg(windows)]
impl Bell {
    fn place(&mut self, area: super::ScreenRect) -> tauri::Result<()> {
        let rect = bell_rect(area);
        if self.placed != Some(rect) {
            let (x, y, size) = rect;
            // Crossing monitors can change DPI and resize the window during the move.
            self.window
                .set_position(tauri::PhysicalPosition::new(x, y))?;
            self.window.set_size(tauri::PhysicalSize::new(size, size))?;
            self.placed = Some(rect);
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Drop for Bell {
    fn drop(&mut self) {
        let _ = self.window.destroy();
    }
}

#[cfg(windows)]
async fn show_bell(app: &AppHandle) -> tauri::Result<Option<Bell>> {
    use super::win32_overlay::{configure_overlay_window, foreground_game_rect, show_no_activate};
    use tauri::{WebviewUrl, WebviewWindowBuilder};
    // A standalone inline SVG page, only while the game is actually visible.
    if foreground_game_rect().is_none() {
        return Ok(None);
    }
    // Start both beats after WebView2 loads, never hold up audio indefinitely.
    let ready = std::sync::Arc::new(tokio::sync::Notify::new());
    let loaded = ready.clone();
    let mut builder =
        WebviewWindowBuilder::new(app, BELL_LABEL, WebviewUrl::App("star-order.html".into()))
            .on_page_load(move |_, payload| {
                if payload.event() == tauri::webview::PageLoadEvent::Finished {
                    loaded.notify_one();
                }
            })
            .title("MaaPetit Star Orders")
            .visible(false)
            .focused(false)
            .focusable(false)
            .decorations(false)
            .shadow(false)
            .resizable(false)
            .transparent(true)
            .always_on_top(true)
            .skip_taskbar(true)
            .inner_size(36., 36.);
    if let Ok(data) = maapetit_storage::get_app_data_dir() {
        builder = builder.data_directory(data.join("cache/webview_data"));
    }
    let mut bell = Bell {
        window: builder.build()?,
        placed: None,
    };
    bell.window.set_ignore_cursor_events(true)?;
    configure_overlay_window(&bell.window, "star_order", true);
    if tokio::time::timeout(Duration::from_secs(2), ready.notified())
        .await
        .is_err()
    {
        log::warn!("Star order bell load timed out");
        return Ok(None);
    }
    let Some(area) = foreground_game_rect() else {
        return Ok(None);
    };
    bell.place(area)?;
    if !show_no_activate(&bell.window) {
        return Ok(None);
    }
    bell.window
        .eval("document.documentElement.classList.add('ringing')")?;
    Ok(Some(bell))
}

#[cfg(windows)]
async fn follow_game(mut bell: Bell) -> tauri::Result<()> {
    use super::win32_overlay::foreground_game_rect;
    let mut z_order = super::z_order::Tracker::default();
    let until = std::time::Instant::now() + Duration::from_secs(20);
    while std::time::Instant::now() < until {
        let Some(area) = foreground_game_rect() else {
            break;
        };
        bell.place(area)?;
        z_order.update(&bell.window, true);
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stopping_twice_cancels_the_sleeping_timer_and_clears_its_slot() {
        let (mut tx, rx) = tokio::sync::oneshot::channel::<()>();
        let worker = tauri::async_runtime::spawn(async move { tx.closed().await });
        *TIMER.lock().unwrap() = Some(worker);
        stop_timer();
        stop_timer();
        assert!(TIMER.lock().unwrap().is_none());
        tauri::async_runtime::block_on(async {
            assert!(tokio::time::timeout(Duration::from_secs(2), rx)
                .await
                .expect("timer task was not cancelled")
                .is_err());
        });
    }

    #[test]
    fn at_most_once_and_no_replay_on_resume_or_clock_rollback() {
        let mut last = 17;
        assert_eq!(
            next_delay(Duration::from_millis(18 * 3600000 - 5)),
            Duration::from_millis(5)
        );
        for (second, expected) in [
            (18 * HOUR, Some(18)),
            (18 * HOUR + 1, None),
            (17 * HOUR, None),
            (19 * HOUR + 59, Some(19)),
            (20 * HOUR + 60, None),
            (21 * HOUR + 1, Some(21)),
            (24 * HOUR, Some(24)),
        ] {
            assert_eq!(take_hour(&mut last, Duration::from_secs(second)), expected);
        }
    }
    #[test]
    fn bell_follows_game_client_origin_and_hud_scale() {
        for (w, h, cx, cy, size) in [
            (1280, 720, 197, 43, 36),
            (1920, 1080, 296, 65, 54),
            (2560, 1440, 394, 86, 72),
            (2560, 1600, 394, 86, 72),
            (3440, 1440, 394, 86, 72),
        ] {
            let r = super::super::ScreenRect {
                left: -900,
                top: 42,
                right: w - 900,
                bottom: h + 42,
            };
            assert_eq!(
                bell_rect(r),
                (cx - 900 - size / 2, cy + 42 - size / 2, size as u32)
            );
        }
    }
}
