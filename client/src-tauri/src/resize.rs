use std::{
    cell::Cell,
    sync::{Arc, Mutex},
};
use tauri::{window::Color, Manager, State, WebviewWindow, WindowEvent};
use winsafe::{COLORREF, HBRUSH, HWND, RECT};

#[derive(Clone, Default)]
pub(crate) struct Canvas(Arc<Mutex<Option<Color>>>);

#[tauri::command]
pub(crate) fn set_main_canvas(
    window: WebviewWindow,
    canvas: State<'_, Canvas>,
    color: Color,
) -> tauri::Result<()> {
    if window.label() == "main" {
        *canvas.0.lock().unwrap() = Some(color);
        window.set_background_color(Some(color))?;
    }
    Ok(())
}

/// WebView2 presents asynchronously. Paint only the newly exposed client area
/// while the previous web frame is still visible.
pub(super) fn paint_exposed_area(window: &WebviewWindow) -> tauri::Result<()> {
    let handle = window.hwnd()?.0 as isize;
    let previous = Cell::new(window.inner_size()?);
    let canvas = Canvas::default();
    window.manage(canvas.clone());
    window.on_window_event(move |event| {
        let WindowEvent::Resized(size) = event else {
            return;
        };
        let old = previous.replace(*size);
        if size.width <= old.width && size.height <= old.height {
            return;
        }
        let Some(Color(r, g, b, _)) = *canvas.0.lock().unwrap() else {
            return;
        };
        // SAFETY: this callback belongs to the live main window and runs on its UI thread.
        let hwnd = unsafe { HWND::from_ptr(handle as _) };
        let Ok(dc) = hwnd.GetDC() else { return };
        let Ok(brush) = HBRUSH::CreateSolidBrush(COLORREF::from_rgb(r, g, b)) else {
            return;
        };
        let rect = RECT {
            left: 0,
            top: 0,
            right: size.width as i32,
            bottom: size.height as i32,
        };
        if size.width > old.width {
            let _ = dc.FillRect(
                RECT {
                    left: old.width as i32,
                    ..rect
                },
                &brush,
            );
        }
        if size.height > old.height {
            let _ = dc.FillRect(
                RECT {
                    top: old.height as i32,
                    right: rect.right.min(old.width as i32),
                    ..rect
                },
                &brush,
            );
        }
    });
    Ok(())
}
