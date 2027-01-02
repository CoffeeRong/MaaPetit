//! Windows Graphics Capture (WGC) FP16 采集 + D3D11 Compute Shader GPU 色调映射。
//!
//! 关键保障：
//! - HDR 使用 scRGB FP16，SDR 直接读取 BGRA8；
//! - D3D11 上下文启用 `ID3D11Multithread::SetMultithreadProtected(true)`；
//! - 通过 `libloading` 动态加载 `d3dcompiler_47.dll` 编译内嵌 HLSL，零静态链接依赖、零 `.cso` 二进制；
//! - Win11 24H2（`build >= 26100`，经 `RtlGetVersion` 真实查询）尽力设置 `MinUpdateInterval` 根据读取模式设置最小间隔；
//! - FrameArrived 持续释放过期帧，普通截图和订阅共享最近的原始 GPU 帧。

use super::display::{query_window_geometry, WindowGeometry};
use super::shader::{
    create_d3d11_pipeline, create_output_targets, ensure_winrt_mta, windows_build_number,
    OutputTargets,
};
use super::{compute_client_crop_best, strip_bgra_to_bgr, ClientCrop, CROP_ROUNDING_TOLERANCE_PX};
use std::ffi::c_void;
use std::mem::size_of;
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
use windows::core::{IInspectable, Interface, HRESULT};
use windows::Foundation::{TimeSpan, TypedEventHandler};
use windows::Graphics::Capture::{
    Direct3D11CaptureFrame, Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession,
};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::HWND;
use windows::Win32::Graphics::Direct3D11::{
    ID3D11Buffer, ID3D11ComputeShader, ID3D11Device, ID3D11DeviceContext, ID3D11ShaderResourceView,
    ID3D11Texture2D, ID3D11UnorderedAccessView, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ,
    D3D11_MAP_WRITE_DISCARD, D3D11_TEXTURE2D_DESC,
};
use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_R16G16B16A16_FLOAT;
use windows::Win32::Graphics::Dxgi::{
    IDXGIDevice, DXGI_ERROR_ACCESS_LOST, DXGI_ERROR_DEVICE_HUNG, DXGI_ERROR_DEVICE_REMOVED,
    DXGI_ERROR_DEVICE_RESET, DXGI_ERROR_DRIVER_INTERNAL_ERROR,
};
use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
use windows::Win32::System::WinRT::Direct3D11::{
    CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess,
};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::UI::WindowsAndMessaging::{IsIconic, IsWindow};

const FIRST_FRAME_TIMEOUT_MS: u32 = 500;
const RESIZE_RETRY_TIMEOUT_MS: u32 = 250;
// One frame in the slot and one being produced. The reader shares the slot's
// frame until replacement and never pins a second frame across requests.
const FRAME_POOL_BUFFERS: i32 = 2;
const MAX_RESIZE_ATTEMPTS: usize = 2;
const MIN_UPDATE_INTERVAL_60FPS_100NS: i64 = 166_667;
const WIN11_24H2_BUILD: u32 = 26100;

/// 32 字节（16 字节对齐）Compute Shader 常量缓冲，与 `hdr_tonemap.hlsl` 严格一致。
#[repr(C)]
#[derive(Clone, Copy)]
struct ShaderParams {
    exposure_scale: f32,
    crop_left: u32,
    crop_top: u32,
    image_width: u32,
    image_height: u32,
    source_width: u32,
    source_height: u32,
    raw: u32,
}

/// 采集错误分类，供上层决定重建设备还是透明回退 8-bit。
#[derive(Debug)]
pub enum CaptureError {
    WindowUnavailable(&'static str),
    DeviceLost(String),
    Transient(String),
    Fatal(String),
}

impl std::fmt::Display for CaptureError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::WindowUnavailable(m) => write!(f, "window unavailable: {m}"),
            Self::DeviceLost(m) => write!(f, "d3d11 device lost: {m}"),
            Self::Transient(m) => write!(f, "transient capture error: {m}"),
            Self::Fatal(m) => write!(f, "fatal capture error: {m}"),
        }
    }
}

// SystemRelativeTime sometimes leads the callback by a refresh interval.
// A frame already delivered at input time cannot show that input.
fn counter_100ns(frequency: i64) -> windows::core::Result<i64> {
    let mut ticks = 0;
    // SAFETY: ticks is a live, writable i64 for the duration of the call.
    unsafe { QueryPerformanceCounter(&mut ticks) }?;
    Ok((i128::from(ticks) * 10_000_000 / i128::from(frequency)) as i64)
}

fn counter_frequency() -> Result<i64, CaptureError> {
    let mut frequency = 0;
    // SAFETY: the system writes the counter frequency to this local.
    unsafe { QueryPerformanceFrequency(&mut frequency) }
        .map_err(|e| CaptureError::Fatal(e.to_string()))?;
    Ok(frequency)
}

struct Captured(Direct3D11CaptureFrame);
impl Drop for Captured {
    fn drop(&mut self) {
        let _ = self.0.Close();
    }
}

// A snapshot may reuse the surface at its original resolution. A subscriber
// must see a newer timestamp, even when another reader just took a snapshot.
struct LatestFrame<T> {
    slot: Mutex<Option<(i64, Arc<T>)>>,
    ready: Condvar,
}

impl<T> LatestFrame<T> {
    fn new() -> Self {
        Self {
            slot: Mutex::new(None),
            ready: Condvar::new(),
        }
    }

    fn publish(&self, stamp: i64, frame: T) {
        let mut slot = self.slot.lock().unwrap_or_else(|e| e.into_inner());
        if slot.as_ref().is_some_and(|(current, _)| *current >= stamp) {
            return;
        }
        let old = slot.replace((stamp, Arc::new(frame)));
        drop(slot);
        self.ready.notify_one();
        drop(old);
    }

    fn read(&self, after: Option<i64>, timeout: Duration) -> Option<(i64, Arc<T>)> {
        let slot = self.slot.lock().unwrap_or_else(|e| e.into_inner());
        let (slot, result) = self
            .ready
            .wait_timeout_while(slot, timeout, |slot| {
                slot.as_ref()
                    .is_none_or(|(stamp, _)| after.is_some_and(|min| *stamp <= min))
            })
            .unwrap_or_else(|e| e.into_inner());
        if result.timed_out() {
            return None;
        }
        slot.clone()
    }

    fn clear(&self) {
        let old = self.slot.lock().unwrap_or_else(|e| e.into_inner()).take();
        drop(old);
    }
}

/// 轻量 RAII `Map`/`Unmap` 守卫：在作用域退出、提前返回或 panic 展开时自动执行 `Unmap`，
/// 避免 D3D11 常量缓冲或 Staging 纹理遗留永久映射的脏状态。
struct MappedResourceGuard<F: FnOnce()> {
    unmap: Option<F>,
}

impl<F: FnOnce()> MappedResourceGuard<F> {
    fn new(unmap: F) -> Self {
        Self { unmap: Some(unmap) }
    }
}

impl<F: FnOnce()> Drop for MappedResourceGuard<F> {
    fn drop(&mut self) {
        if let Some(unmap) = self.unmap.take() {
            unmap();
        }
    }
}

/// 部分初始化清理守卫：在 `WgcCapturer::new` 任一中途错误或 panic 路径自动注销
/// `FrameArrived` 并关闭 `session` / `frame_pool`，避免泄漏回调与 `Arc<EventHandle>`。
struct WgcInitGuard {
    frame_pool: Option<Direct3D11CaptureFramePool>,
    frame_token: Option<i64>,
    session: Option<GraphicsCaptureSession>,
}

impl WgcInitGuard {
    fn new(frame_pool: Direct3D11CaptureFramePool) -> Self {
        Self {
            frame_pool: Some(frame_pool),
            frame_token: None,
            session: None,
        }
    }

    fn frame_pool(&self) -> &Direct3D11CaptureFramePool {
        self.frame_pool
            .as_ref()
            .expect("frame_pool present during init")
    }

    fn into_parts(mut self) -> (Direct3D11CaptureFramePool, i64, GraphicsCaptureSession) {
        let frame_pool = self.frame_pool.take().expect("frame_pool initialized");
        let frame_token = self.frame_token.take().expect("frame_token initialized");
        let session = self.session.take().expect("session initialized");
        (frame_pool, frame_token, session)
    }
}

impl Drop for WgcInitGuard {
    fn drop(&mut self) {
        if let Some(pool) = self.frame_pool.take() {
            if let Some(token) = self.frame_token.take() {
                let _ = pool.RemoveFrameArrived(token);
            }
            if let Some(session) = self.session.take() {
                let _ = session.Close();
            }
            let _ = pool.Close();
        }
    }
}

pub(crate) fn is_device_lost_hr(code: HRESULT) -> bool {
    code == DXGI_ERROR_DEVICE_REMOVED
        || code == DXGI_ERROR_DEVICE_RESET
        || code == DXGI_ERROR_DEVICE_HUNG
        || code == DXGI_ERROR_DRIVER_INTERNAL_ERROR
        || code == DXGI_ERROR_ACCESS_LOST
}

enum FrameOutcome {
    Captured((u32, u32)),
    NeedsRecreate(SizeInt32),
}

/// 窗口级 WGC 采集、GPU 缩放与色调映射会话。
pub struct WgcCapturer {
    raw: bool,
    streaming: bool,
    hwnd: isize,
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    winrt_device: IDirect3DDevice,
    shader: ID3D11ComputeShader,
    cbuffer: ID3D11Buffer,
    _item: GraphicsCaptureItem,
    frame_pool: Direct3D11CaptureFramePool,
    session: GraphicsCaptureSession,
    frame_token: i64,
    latest: Arc<LatestFrame<Captured>>,
    pool_size: SizeInt32,
    targets: Option<OutputTargets>,
}

#[derive(Clone, Copy)]
pub(crate) struct StreamSize {
    pub source: (u32, u32),
    pub target: (u32, u32),
}
fn pixel_format(raw: bool) -> DirectXPixelFormat {
    if raw {
        DirectXPixelFormat::B8G8R8A8UIntNormalized
    } else {
        DirectXPixelFormat::R16G16B16A16Float
    }
}
enum Output<'a> {
    Snapshot(&'a mut Vec<u8>),
    Stream((u32, u32), &'a mut [u8]),
}

impl WgcCapturer {
    pub fn is_sdr(&self) -> bool {
        self.raw
    }

    pub fn new(hwnd_raw: isize, raw: bool) -> Result<Self, CaptureError> {
        let hwnd = HWND(hwnd_raw as *mut c_void);
        if hwnd_raw == 0 || !unsafe { IsWindow(Some(hwnd)) }.as_bool() {
            return Err(CaptureError::WindowUnavailable("窗口句柄无效"));
        }
        if unsafe { IsIconic(hwnd) }.as_bool() {
            return Err(CaptureError::WindowUnavailable("窗口已最小化"));
        }
        ensure_winrt_mta();

        // 1. 创建硬件 D3D11 设备（多线程保护）、Compute Shader 与 32B 动态常量缓冲
        let (device, context, shader, cbuffer) =
            create_d3d11_pipeline(size_of::<ShaderParams>() as u32).map_err(CaptureError::Fatal)?;

        // 2. 绑定 WinRT IDirect3DDevice 与窗口级 GraphicsCaptureItem
        let dxgi_dev: IDXGIDevice = device
            .cast()
            .map_err(|e| CaptureError::Fatal(format!("cast IDXGIDevice 失败: {e}")))?;
        let inspectable = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi_dev) }
            .map_err(|e| CaptureError::Fatal(format!("CreateDirect3D11Device 失败: {e}")))?;
        let winrt_device: IDirect3DDevice = inspectable
            .cast()
            .map_err(|e| CaptureError::Fatal(format!("cast IDirect3DDevice 失败: {e}")))?;

        let interop = windows::core::factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()
            .map_err(|e| {
                CaptureError::Fatal(format!("获取 IGraphicsCaptureItemInterop 失败: {e}"))
            })?;
        let item: GraphicsCaptureItem = unsafe { interop.CreateForWindow(hwnd) }
            .map_err(|e| CaptureError::Fatal(format!("CreateForWindow 失败: {e}")))?;
        let item_size = item
            .Size()
            .map_err(|e| CaptureError::Fatal(format!("读取 GraphicsCaptureItem.Size 失败: {e}")))?;
        if item_size.Width <= 0 || item_size.Height <= 0 {
            return Err(CaptureError::WindowUnavailable("WGC 目标尺寸为空"));
        }

        // 4. 创建双缓冲帧池，回调独占取帧
        let frame_pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            &winrt_device,
            pixel_format(raw),
            FRAME_POOL_BUFFERS,
            item_size,
        )
        .map_err(|e| CaptureError::Fatal(format!("CreateFreeThreaded 失败: {e}")))?;
        let mut init_guard = WgcInitGuard::new(frame_pool);

        let frequency = counter_frequency()?;
        let latest = Arc::new(LatestFrame::new());
        let slot = latest.clone();
        let handler = TypedEventHandler::<Direct3D11CaptureFramePool, IInspectable>::new(
            move |pool, _args| {
                if let Some(pool) = pool.as_ref() {
                    while let Ok(frame) = pool.TryGetNextFrame() {
                        let frame = Captured(frame);
                        let received = counter_100ns(frequency)?;
                        let stamp = frame.0.SystemRelativeTime()?.Duration;
                        slot.publish(stamp.min(received), frame);
                    }
                }
                Ok(())
            },
        );
        let frame_token = init_guard
            .frame_pool()
            .FrameArrived(&handler)
            .map_err(|e| CaptureError::Fatal(format!("注册 FrameArrived 失败: {e}")))?;
        init_guard.frame_token = Some(frame_token);

        let session = init_guard
            .frame_pool()
            .CreateCaptureSession(&item)
            .map_err(|e| CaptureError::Fatal(format!("CreateCaptureSession 失败: {e}")))?;
        // 尽力关闭黄色采集边框与光标叠加（旧版 Windows 10 不支持时忽略错误）。
        let _ = session.SetIsBorderRequired(false);
        let _ = session.SetIsCursorCaptureEnabled(false);
        // Win11 24H2+ 限制帧池推送至 ~60fps，避免 144Hz/240Hz 高刷屏无谓灌帧。
        if windows_build_number() >= WIN11_24H2_BUILD {
            let _ = session.SetMinUpdateInterval(TimeSpan {
                Duration: MIN_UPDATE_INTERVAL_60FPS_100NS,
            });
        }
        init_guard.session = Some(session);
        init_guard
            .session
            .as_ref()
            .expect("session initialized")
            .StartCapture()
            .map_err(|e| CaptureError::Fatal(format!("StartCapture 失败: {e}")))?;

        let (frame_pool, frame_token, session) = init_guard.into_parts();

        Ok(Self {
            raw,
            streaming: false,
            hwnd: hwnd_raw,
            device,
            context,
            winrt_device,
            shader,
            cbuffer,
            _item: item,
            frame_pool,
            session,
            frame_token,
            latest,
            pool_size: item_size,
            targets: None,
        })
    }

    fn set_streaming(&mut self, streaming: bool) {
        if self.streaming != streaming {
            self.streaming = streaming;
            if windows_build_number() >= WIN11_24H2_BUILD {
                let _ = self.session.SetMinUpdateInterval(TimeSpan {
                    Duration: if streaming {
                        10_000
                    } else {
                        MIN_UPDATE_INTERVAL_60FPS_100NS
                    },
                });
            }
        }
    }

    /// Maa consumes a full-size client image and handles its own scaling.
    pub fn capture_bgr(
        &mut self,
        exposure_scale: f32,
        out_bgr: &mut Vec<u8>,
    ) -> Result<(u32, u32), CaptureError> {
        if !unsafe { IsWindow(Some(HWND(self.hwnd as _))) }.as_bool() {
            return Err(CaptureError::WindowUnavailable("窗口已关闭"));
        }
        if unsafe { IsIconic(HWND(self.hwnd as _)) }.as_bool() {
            return Err(CaptureError::WindowUnavailable("窗口已最小化"));
        }
        ensure_winrt_mta();

        self.set_streaming(false);
        for attempt in 0..MAX_RESIZE_ATTEMPTS {
            let geom = query_window_geometry(HWND(self.hwnd as _))
                .map_err(CaptureError::WindowUnavailable)?;
            let wait = if attempt == 0 {
                FIRST_FRAME_TIMEOUT_MS
            } else {
                RESIZE_RETRY_TIMEOUT_MS
            };
            let (_, frame) = self
                .latest
                .read(None, Duration::from_millis(wait.into()))
                .ok_or_else(|| CaptureError::Transient("等待 WGC 帧超时".into()))?;
            let outcome =
                self.process_frame(&frame.0, geom, exposure_scale, Output::Snapshot(out_bgr));
            drop(frame);
            match outcome? {
                FrameOutcome::Captured(size) => return Ok(size),
                FrameOutcome::NeedsRecreate(new_size) => {
                    // 先 Close 旧帧再 Recreate 帧池，随后做一次 ~250ms 短等待直接取新尺寸帧。
                    self.recreate_pool(new_size)?;
                    if attempt + 1 >= MAX_RESIZE_ATTEMPTS {
                        return Err(CaptureError::Transient(
                            "窗口持续缩放，已重建 WGC 帧池".into(),
                        ));
                    }
                }
            }
        }
        Err(CaptureError::Transient("等待 WGC 帧超时".into()))
    }

    pub(crate) fn next_bgr(
        &mut self,
        size: StreamSize,
        after: i64,
        exposure: f32,
        out: &mut [u8],
    ) -> Result<Option<i64>, CaptureError> {
        let geom =
            query_window_geometry(HWND(self.hwnd as _)).map_err(CaptureError::WindowUnavailable)?;
        if size.source != (geom.client_size[0] as u32, geom.client_size[1] as u32) {
            return Err(CaptureError::WindowUnavailable("window resized"));
        }
        ensure_winrt_mta();
        self.set_streaming(true);
        let Some((stamp, frame)) = self.latest.read(Some(after), Duration::from_millis(200)) else {
            // A removed D3D device can stop producing callbacks altogether.
            unsafe { self.device.GetDeviceRemovedReason() }
                .map_err(|e| CaptureError::DeviceLost(e.to_string()))?;
            return Ok(None);
        };
        let result = self.process_frame(&frame.0, geom, exposure, Output::Stream(size.target, out));
        drop(frame);
        match result? {
            FrameOutcome::Captured(_) => Ok(Some(stamp)),
            FrameOutcome::NeedsRecreate(new_size) => {
                self.recreate_pool(new_size)?;
                Err(CaptureError::Transient("frame size changed".into()))
            }
        }
    }

    fn recreate_pool(&mut self, new_size: SizeInt32) -> Result<(), CaptureError> {
        if new_size.Width <= 0 || new_size.Height <= 0 {
            return Err(CaptureError::WindowUnavailable("重建尺寸无效"));
        }
        self.latest.clear();
        self.frame_pool
            .Recreate(
                &self.winrt_device,
                pixel_format(self.raw),
                FRAME_POOL_BUFFERS,
                new_size,
            )
            .map_err(|e| {
                if is_device_lost_hr(e.code()) {
                    CaptureError::DeviceLost(format!("Recreate 设备丢失: {e}"))
                } else {
                    CaptureError::Transient(format!("Recreate 失败: {e}"))
                }
            })?;
        self.latest.clear();
        self.pool_size = new_size;
        Ok(())
    }

    fn ensure_targets(&mut self, width: u32, height: u32) -> Result<(), CaptureError> {
        if self
            .targets
            .as_ref()
            .is_some_and(|t| t.width == width && t.height == height)
        {
            return Ok(());
        }
        let created = create_output_targets(&self.device, width, height)
            .map_err(|(stage, err)| self.classify_d3d_err(stage, err))?;
        self.targets = Some(created);
        Ok(())
    }

    fn process_frame(
        &mut self,
        frame: &Direct3D11CaptureFrame,
        geom: WindowGeometry,
        exposure_scale: f32,
        output: Output<'_>,
    ) -> Result<FrameOutcome, CaptureError> {
        let content_size = frame
            .ContentSize()
            .map_err(|e| CaptureError::Transient(format!("ContentSize 失败: {e}")))?;
        if content_size.Width != self.pool_size.Width
            || content_size.Height != self.pool_size.Height
        {
            return Ok(FrameOutcome::NeedsRecreate(content_size));
        }

        let surface = frame
            .Surface()
            .map_err(|e| CaptureError::Transient(format!("Surface 失败: {e}")))?;
        let access: IDirect3DDxgiInterfaceAccess = surface.cast().map_err(|e| {
            CaptureError::Transient(format!("cast IDirect3DDxgiInterfaceAccess 失败: {e}"))
        })?;
        let src_tex: ID3D11Texture2D = unsafe { access.GetInterface() }
            .map_err(|e| self.classify_d3d_err("Surface.GetInterface", e))?;

        let mut desc = D3D11_TEXTURE2D_DESC::default();
        unsafe { src_tex.GetDesc(&mut desc) };
        if desc.Format
            != if self.raw {
                windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM
            } else {
                DXGI_FORMAT_R16G16B16A16_FLOAT
            }
        {
            return Err(CaptureError::Fatal(format!(
                "WGC 纹理格式不匹配: {:?}",
                desc.Format
            )));
        }
        if desc.Width < content_size.Width as u32 || desc.Height < content_size.Height as u32 {
            return Ok(FrameOutcome::NeedsRecreate(content_size));
        }

        let content_wh = [content_size.Width as u32, content_size.Height as u32];
        let crop = compute_client_crop_best(
            geom.dwm_rect,
            geom.window_rect,
            geom.client_origin,
            geom.client_size,
            content_wh,
        )
        .or_else(|| {
            let dw = (i64::from(content_wh[0]) - i64::from(geom.client_size[0])).abs();
            let dh = (i64::from(content_wh[1]) - i64::from(geom.client_size[1])).abs();
            if dw <= CROP_ROUNDING_TOLERANCE_PX && dh <= CROP_ROUNDING_TOLERANCE_PX {
                Some(ClientCrop {
                    left: 0,
                    top: 0,
                    width: content_wh[0],
                    height: content_wh[1],
                })
            } else {
                None
            }
        })
        .ok_or_else(|| CaptureError::Transient("客户区裁剪越界（窗口可能正在缩放）".into()))?;

        let ((width, height), out_bgr) = match output {
            Output::Stream(size, pixels) => (size, pixels),
            Output::Snapshot(pixels) => {
                let bytes = (crop.width as usize)
                    .checked_mul(crop.height as usize)
                    .and_then(|n| n.checked_mul(3))
                    .ok_or_else(|| CaptureError::Transient("Invalid snapshot extent".into()))?;
                pixels.resize(bytes, 0);
                ((crop.width, crop.height), pixels.as_mut_slice())
            }
        };
        self.ensure_targets(width, height)?;
        let mut srv_opt: Option<ID3D11ShaderResourceView> = None;
        unsafe {
            self.device
                .CreateShaderResourceView(&src_tex, None, Some(&mut srv_opt))
        }
        .map_err(|e| self.classify_d3d_err("CreateShaderResourceView", e))?;
        let srv = srv_opt.ok_or_else(|| CaptureError::Transient("SRV 为空".into()))?;

        // 更新常量缓冲（RAII 守卫确保空指针提前返回或异常展开时均自动 Unmap）
        {
            let mut cb_map = D3D11_MAPPED_SUBRESOURCE::default();
            unsafe {
                self.context.Map(
                    &self.cbuffer,
                    0,
                    D3D11_MAP_WRITE_DISCARD,
                    0,
                    Some(&mut cb_map),
                )
            }
            .map_err(|e| self.classify_d3d_err("Map(cbuffer)", e))?;
            let _cb_guard = MappedResourceGuard::new(|| unsafe {
                self.context.Unmap(&self.cbuffer, 0);
            });
            if cb_map.pData.is_null() {
                return Err(CaptureError::Transient("Map(cbuffer) 返回空指针".into()));
            }
            unsafe {
                std::ptr::write_unaligned(
                    cb_map.pData as *mut ShaderParams,
                    ShaderParams {
                        exposure_scale,
                        crop_left: crop.left,
                        crop_top: crop.top,
                        image_width: width,
                        image_height: height,
                        source_width: crop.width,
                        source_height: crop.height,
                        raw: self.raw as u32,
                    },
                );
            }
        }

        let targets = self.targets.as_ref().expect("ensure_targets initialized");
        let srvs = [Some(srv)];
        let uavs = [Some(targets.uav.clone())];
        let cbs = [Some(self.cbuffer.clone())];
        let gx = width.div_ceil(16);
        let gy = height.div_ceil(16);
        unsafe {
            self.context.CSSetShader(&self.shader, None);
            self.context.CSSetConstantBuffers(0, Some(&cbs));
            self.context.CSSetShaderResources(0, Some(&srvs));
            self.context
                .CSSetUnorderedAccessViews(0, 1, Some(uavs.as_ptr()), None);
            self.context.Dispatch(gx, gy, 1);
            // 立即解绑 SRV/UAV，释放对 WGC 帧池纹理的持有避免饥饿。
            let empty_srv: [Option<ID3D11ShaderResourceView>; 1] = [None];
            let empty_uav: [Option<ID3D11UnorderedAccessView>; 1] = [None];
            self.context.CSSetShaderResources(0, Some(&empty_srv));
            self.context
                .CSSetUnorderedAccessViews(0, 1, Some(empty_uav.as_ptr()), None);
            self.context
                .CopyResource(&targets.staging, &targets.uav_tex);
        }

        let ok = {
            let mut stg_map = D3D11_MAPPED_SUBRESOURCE::default();
            unsafe {
                self.context
                    .Map(&targets.staging, 0, D3D11_MAP_READ, 0, Some(&mut stg_map))
            }
            .map_err(|e| self.classify_d3d_err("Map(staging)", e))?;
            let _stg_guard = MappedResourceGuard::new(|| unsafe {
                self.context.Unmap(&targets.staging, 0);
            });
            let row_pitch = stg_map.RowPitch as usize;
            let w = width as usize;
            let h = height as usize;
            let mapped_len = h
                .saturating_sub(1)
                .saturating_mul(row_pitch)
                .saturating_add(w.saturating_mul(4));
            if stg_map.pData.is_null() {
                false
            } else {
                let slice =
                    unsafe { std::slice::from_raw_parts(stg_map.pData as *const u8, mapped_len) };
                strip_bgra_to_bgr(slice, row_pitch, w, h, out_bgr)
            }
        };
        if !ok {
            return Err(CaptureError::Transient("Staging BGRA->BGR 剥离失败".into()));
        }

        Ok(FrameOutcome::Captured((width, height)))
    }

    fn classify_d3d_err(&self, stage: &str, err: windows::core::Error) -> CaptureError {
        if is_device_lost_hr(err.code()) {
            return CaptureError::DeviceLost(format!("{stage}: {err}"));
        }
        // `GetDeviceRemovedReason` 返回任意 Err(_) 均表明设备已移除/挂起/内部异常，须重建设备。
        if let Err(reason) = unsafe { self.device.GetDeviceRemovedReason() } {
            return CaptureError::DeviceLost(format!("{stage} (removed): {reason}"));
        }
        CaptureError::Transient(format!("{stage}: {err}"))
    }
}

impl Drop for WgcCapturer {
    fn drop(&mut self) {
        // 确保跨线程析构时当前线程已初始化 WinRT，避免在非 MTA 线程释放 WinRT 对象异常。
        ensure_winrt_mta();
        let _ = self.frame_pool.RemoveFrameArrived(self.frame_token);
        let _ = self.session.Close();
        self.latest.clear();
        let _ = self.frame_pool.Close();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;
    use std::panic::{catch_unwind, AssertUnwindSafe};
    use windows::Win32::Foundation::{E_FAIL, S_OK};

    #[test]
    #[ignore = "requires MAAPETIT_WGC_HWND for an animating local window"]
    fn live_snapshot_and_stream_after_idle() {
        let hwnd = std::env::var("MAAPETIT_WGC_HWND").unwrap().parse().unwrap();
        let frequency = counter_frequency().unwrap();
        let now = || counter_100ns(frequency).unwrap();
        for raw in [true, false] {
            let mut cap = WgcCapturer::new(hwnd, raw).unwrap();
            let mut snapshot = Vec::new();
            let source = cap.capture_bgr(1., &mut snapshot).unwrap();
            let size = StreamSize {
                source,
                target: (1280, 720),
            };
            let mut pixels = vec![0; 1280 * 720 * 3];
            for pause in [50, 200, 1000, 5000] {
                let after = now();
                std::thread::sleep(Duration::from_millis(pause));
                let request = now();
                let stamp = cap.next_bgr(size, after, 1., &mut pixels).unwrap().unwrap();
                let delivered = now();
                assert!(stamp > after && stamp <= delivered);
                assert_eq!(cap.capture_bgr(1., &mut snapshot).unwrap(), source);
                eprintln!("raw={raw} source={source:?} idle_ms={pause} age_us={} read_us={} snapshot_us={}",
                    (delivered - stamp) / 10, (delivered - request) / 10, (now() - delivered) / 10);
            }
        }
    }

    #[test]
    fn snapshots_and_subscribers_share_the_latest_surface_until_reset() {
        let frames = LatestFrame::new();
        let now = Duration::ZERO;
        frames.publish(10, "first");
        let (stamp, borrowed) = frames.read(Some(0), now).unwrap();
        assert!(frames.read(Some(stamp), now).is_none());
        assert!(Arc::ptr_eq(&borrowed, &frames.read(None, now).unwrap().1));
        frames.publish(30, "new");
        frames.publish(20, "late callback");
        assert_eq!(frames.read(None, now).unwrap().0, 30);
        assert_eq!(frames.read(Some(stamp), now).unwrap().0, 30);
        assert_eq!(*borrowed, "first");
        frames.clear();
        assert!(frames.read(None, now).is_none());
        frames.publish(40, "recovered");
        assert_eq!(frames.read(Some(30), now).unwrap().0, 40);
    }

    #[test]
    fn is_device_lost_hr_covers_all_dxgi_removal_codes() {
        for hr in [
            DXGI_ERROR_DEVICE_REMOVED,
            DXGI_ERROR_DEVICE_RESET,
            DXGI_ERROR_DEVICE_HUNG,
            DXGI_ERROR_DRIVER_INTERNAL_ERROR,
            DXGI_ERROR_ACCESS_LOST,
        ] {
            assert!(is_device_lost_hr(hr), "expected device-lost for {hr:?}");
        }
        assert!(!is_device_lost_hr(S_OK));
        assert!(!is_device_lost_hr(E_FAIL));
    }

    #[test]
    fn mapped_resource_guard_unmaps_on_normal_exit_and_panic_unwind() {
        let unmap_count = Cell::new(0usize);
        {
            let _guard = MappedResourceGuard::new(|| {
                unmap_count.set(unmap_count.get() + 1);
            });
            assert_eq!(unmap_count.get(), 0);
        }
        assert_eq!(unmap_count.get(), 1);

        let panicked = catch_unwind(AssertUnwindSafe(|| {
            let _guard = MappedResourceGuard::new(|| {
                unmap_count.set(unmap_count.get() + 1);
            });
            panic!("simulated map write panic");
        }));
        assert!(panicked.is_err());
        assert_eq!(unmap_count.get(), 2);
    }
}
