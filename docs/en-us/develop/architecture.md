# Architecture

MaaPetit runs as a single desktop process (`MaaPetit.exe`, built from the Tauri 2 Rust binary `mxu.exe`) paired with an isolated Python 3.12.10 Agent child process managed through MaaFramework IPC.

## Four-Layer System Diagram

```text
+-------------------------------------------------------------------------+
|  Desktop UI (React 19 + TypeScript + Zustand)  &  Remote Browser SPA    |
|  - Task queue, 8 accent themes, fishing stats, 3 offline workbenches    |
+------------------------+------------------------------+-----------------+
                         | Tauri IPC                    | HTTP / WS (:12701)
                         v                              v
+-------------------------------------------------------------------------+
|  Tauri 2 Rust Host (client/src-tauri, binary: mxu)                      |
|  - commands/* (26 modules)     - Axum Web Server + /ws broadcast        |
|  - WH_MOUSE_LL mouse_guard     - HDR WGC FP16 + D3D11 CS Tonemap Proxy  |
|  - Incremental updater & multi-mirror speed switcher  - Sentry (no PII) |
+------------------------------------+------------------------------------+
                                     | C FFI + ControllerBound RAII
                                     v
+-------------------------------------------------------------------------+
|  MaaFramework 5.14.2 (maafw/*.dll)                                      |
|  - Win32Controller (FramePool + Seize) or CustomController (HDR BGR)    |
|  - Resource bundle (pipeline/*.json + PP-OCRv6 small) at 720p short side|
+------------------------------------+------------------------------------+
                                     | AgentServer Unix/Win32 socket IPC
                                     v
+-------------------------------------------------------------------------+
|  Python 3.12.10 Agent (agent/main.py)                                   |
|  - registration.py (@agent_action / @agent_recognition + FailureEvidence|
|  - task_control.py (ForegroundSession) & mouse_guard.py (SHM client)    |
|  - ort_ctypes.py v2 -> maafw/onnxruntime_maa.dll (fish_det, coastal_seg)|
|  - navigation/ (5 modules), fishing/cooking/daily/resident-assist loops |
+-------------------------------------------------------------------------+

External setup sidecar (runs only when MaaPetit.exe is closed for writes):
  AI Client  <-- stdio JSON-RPC 2.0 -->  python ai/mcp_server.py (8 tools)
```

## Frontend & Offline Workbenches (`client/src/`)

The frontend uses React 19, Vite, and Zustand stores, sharing the same bundle between the Tauri WebView2 window and the embedded Axum web server:

- **Queue & configuration UI**: parses `interface.json` and its 10 imported JSON fragments at runtime, compiling user selections into `pipeline_override` payloads persisted in `config/mxu-MaaPetit.json`.
- **Theme engine**: supports dark and light modes with 8 accent presets (`quece` default, `petit`, `starlight`, `sakura`, `terracotta`, `violet`, `twilight`, `crimson`) under `client/src/themes/presets/accents/`.
- **Offline planning workbenches**: pure client-side calculators requiring no game connection:
  - `client/src/utils/cropPlantingData.ts`: 17 crops, 68 radiant crop kings, 153 fruit entries, 6 mutation color tags, 5-tier `RADIANT_PITY_TABLE`, and 12 planting progression levels (`PLANTING_LEVELS`).
  - `client/src/utils/flowerHybrid.ts`: 4 categories, 13 flower families (6 standard, 6 starry sea, 1 seasonal), and 17 top-level breeding groups (up to 300 planted slots).
  - `client/src/utils/cuisineRecipes.ts`: all 165 recipes (`simple`: 44, `signature`: 43, `banquet`: 32, `free`: 9, `secret`: 25, `miracle`: 8, `mysterious`: 4) across 4 cookware types and 8 buff categories.

## Tauri 2 Rust Host (`client/src-tauri/`)

The Rust backend coordinates native OS hooks, MaaFramework FFI lifetimes, remote control, and updates:

- **`src/commands/` (26 modules)**: Tauri command handlers covering MaaFramework lifecycle (`maa_core.rs`, `maa_agent.rs`), fishing harvest aggregation (`fishing_stats.rs`), update mirror probing and delta patching (`update.rs`, `update_mirrors.rs`), diagnostic bundles (`task_diagnostics.rs`, `diagnostic_upload.rs`), and telemetry (`telemetry.rs`).
- **`src/mouse_guard.rs`**: hosts a low-level Windows mouse hook (`WH_MOUSE_LL`) controlled over named shared memory (`"MPMG"`, magic `0x4D50_4D47`) so background synthetic clicks are never deflected by physical mouse movement.
- **`src/webview2/`**: detects missing Microsoft Edge WebView2 runtimes on clean Windows installations (`detection.rs`, `dialog.rs`, `install.rs`) and guides bootstrap installation.

### HDR WGC FP16 + GPU Tone Mapping (`client/src-tauri/src/hdr/`)

Standard 8-bit window capture blows out highlights and shifts UI template colors when Windows HDR is active. `src/hdr/` solves this inside Rust without external build tools:

| File | Role |
| --- | --- |
| `mod.rs` | Cross-platform `HdrCaptureMode` (`auto` / `force` / `off`), `HdrRuntimeConfig` atomics, brightness range (`50..=150%`, default `100%`), `TONEMAP_KNEE = 0.6`, and offline unit-test math |
| `display.rs` | Queries Windows `DisplayConfig` to detect true HDR output on the game window's monitor (excluding Windows 11 Auto Color Management) and reads the SDR white level (fallback `DEFAULT_SDR_WHITE_NITS = 203.0`, clamped `80..=1000` nit) |
| `wgc_capture.rs` | Captures `R16G16B16A16_FLOAT` (scRGB FP16, `FP16_MAX = 65504.0`) frames via Windows Graphics Capture, crops client bounds within `CROP_ROUNDING_TOLERANCE_PX = 2`, and dispatches GPU tone mapping |
| `shader.rs` & `hdr_tonemap.hlsl` | Dynamically loads Windows' built-in `d3dcompiler_47.dll` at runtime via `libloading` to compile the embedded `hdr_tonemap.hlsl` (`cs_5_0`) D3D11 Compute Shader. Adds **zero new Cargo crates** (`Cargo.lock` unchanged) and requires **no `fxc.exe`** on build hosts |
| `controller_proxy.rs` | Wraps the native `Win32Controller` using `MaaCustomControllerCreate`, writing tone-mapped 8-bit BGR pixels directly into MaaFramework's frame buffer with **zero PNG encode/decode round-trip** while delegating mouse/keyboard `Seize` input to the inner Win32 handle |
| `ffi.rs` | Raw C ABI declarations for MaaFramework custom controller callbacks and buffer setters |
| `managed.rs` | `ManagedController`, `BoundTasker`, and `BoundAgentClient` (`ControllerBound` RAII wrappers) enforcing strict teardown order so native callbacks never outlive the proxy |

`hdrCaptureMode` (`auto` by default, `force`, or `off`) is desktop-only (`isTauri()`); switching between `off` and `auto`/`force` requires reconnecting, whereas `hdrBrightness` (`50%` to `150%`, step `5%`) updates an atomic multiplier live without reconnecting. On the Python side, `coastal_samples.py`, `telemetry.py`, and `fishing_vision.py` recognize `custom+hwnd` controller metadata and exempt Windows Graphics Capture border pixels properly.

### Axum Web Server (`src/web_server.rs`, `src/ws_broadcast.rs`)

- **Port & binding**: defaults to `DEFAULT_PORT = 12701` (probing `12702..` if busy). Binds `127.0.0.1` by default, or `0.0.0.0` when `allowLanAccess` is enabled; changing port or LAN binding requires restarting the application.
- **Endpoints**: serves the compiled frontend SPA alongside `/ws` (WebSocket state, log, and frame stream), `/interface`, `/account-state`, `/fishing-stats`, `/logs`, `/heartbeat`, `/maa/state`, `/maa/devices`, `/maa/windows`, and `/maa/instances/:id/*` for instance queue control and live screenshots from phones or LAN browsers.

## Python 3.12 Agent Core (`agent/`)

`agent/main.py` sets `MAAFW_BINARY_PATH` to `<root>/maafw` when present, initializes `Toolkit.init_option`, imports all 11 action modules and 1 recognition module, and connects `AgentServer` to the `<socket_id>` passed by MaaFramework.

### Execution Guards & Cooperative Control

- **`agent/registration.py`**: `@agent_action(name, stop_on_failure=...)` and `@agent_recognition(name)` wrap every callback in `action_profile`, `message_scope`, `telemetry_scope`, and `task_session`. Unhandled Python exceptions are caught, logged with `FailureEvidence` snapshots, reported to the UI via `MaaPetit_Daily_Message`, and converted to `False` so `ctypes` boolean callbacks never return undefined values. `local_registration(resource)` rebinds fresh handler instances with completion `Event` guards when the startup coordinator runs a local MaaFramework session.
- **`agent/task_control.py`**: `ForegroundSession` implements cooperative foreground monitoring based on `MaaPetit_FocusLost` (`pause`, `return`, or `background`), caches a single `context.tasker.controller` proxy per root scope, subtracts `paused_seconds` from active deadlines, and runs `validate_frame()` against `GameDisplayProfile` (`Windowed16x9` or `Fullscreen16x10`) before permitting clicks. Pause transitions are lock-protected, and `active_seconds()` exposes a non-blocking active-time snapshot (monotonic time minus settled and in-flight pauses) for the standalone Spot/Coastal/Bazaar fishing-stat `duration_secs` (the resident assist keeps the plain monotonic clock), safe for nested callbacks and cross-thread use.
- **`agent/mouse_guard.py`**: pairs with Rust's `WH_MOUSE_LL` hook during `background` cursor borrows (`450 ms` renewable lease). It waits until physical mouse buttons and cursor motion are idle, blocks physical hand motion from shifting the target click, accumulates physical `(accum_dx, accum_dy)` deltas in shared memory, and restores the cursor to `saved + delta` (clamped to the virtual desktop).

### Zero-Wheel ONNX Inference (`agent/ort_ctypes.py` v2)

Rather than shipping a separate `onnxruntime` Python wheel, `ort_ctypes.py` binds directly to the C API (`OrtGetApiBase`, API versions `17`, `14`, `10`) of `onnxruntime_maa.dll` already bundled inside MaaFramework:

- `find_onnxruntime_dll()` probes `MAAFW_BINARY_PATH`, `<repo>/maafw/`, `<cwd>/maafw/`, `<python>/../maafw/`, and `importlib.util.find_spec("maa")` `bin/onnxruntime_maa.dll`.
- Every `OrtSessionOptions`, `OrtSession`, `OrtValue`, `OrtTensorTypeAndShapeInfo`, allocator string, and `OrtStatus` pointer is deterministically freed on both normal and error paths.
- Callers (`coastal_ai.py`, `fishing_vision.py`) guard session access under lock (`net is None` check before inference) and fall back cleanly to OpenCV `cv2.dnn` if the DLL is unavailable.

### Navigation & Vision Subsystems

- **`agent/navigation/` (5 modules)**:
  - `models.py`: shared coordinates, result structs, and `NavigationError` / `GameWindowClosed` exceptions.
  - `controller.py`: keyboard/camera movement primitives integrated with `ForegroundSession`.
  - `beacon_nav.py`: 3D HUD tracking-beacon visual servoing.
  - `map_return.py`: opens the `M` map for multi-ring 2D position matching, computes 360-degree sea bearings to walk back to the coast when starting inland or drifting off course, clears temporary tracking pins, and emits an immediate in-place message if started inside town or beside freshwater.
  - `smooth_turn.py`: S-curve 180-degree camera turnaround servo written in pure Python (`ctypes` / math only, zero `cv2` or `numpy` dependency) for rock/dead-end reversals during coastal patrol.
- **Fishing, Radiant Catches & Safe Auto-Eat**:
  - `fish_rarity.py` and `fishing_vision.py`: combines `fish_det.onnx` shadow detection with `recognize_catch_info()`, matching dialogue bubbles against `ALL_KNOWN_FISH_NAMES` (including 42 `EXTRA_FISH_NAMES`) to record first-time catches and radiant individuals (`fishing_stats.py` + `FishingReportPanel.tsx`).
  - `food_vision.py`: verifies an unobstructed main HUD before pressing `Z` to consume stamina food so popups or transitions do not swallow keystrokes.

## Telemetry & Privacy Boundaries

Telemetry endpoints are declared in `interface.json` (`telemetry.sentry`), subject to five strict code-level boundaries:

1. **Blocked in dev/debug builds**: `telemetryService.ts` (`isTelemetryBlockedByBuild()`) disables reporting whenever `import.meta.env.DEV` is true or the build is non-production.
2. **No default PII**: Rust initializes Sentry (`commands/telemetry.rs`) with `send_default_pii(false)` and identifies installations solely by a one-way hashed anonymous `MACHINE_ID`.
3. **Four user opt-out switches**: users can toggle `helpImproveSoftware`, `helpImproveRouteTelemetry`, `helpImproveCoastalSamples`, and `helpImproveBlessingStats` independently in settings.
4. **Free-text redaction**: `summarizeInputValue()` in `telemetryService.ts` collapses every free-text input (`StartGameProgram`, `Redeem_Codes`, `Nav_CustomNpc`, pickup/dialogue keywords, webhook URLs) to `'filled'` or `'empty'`, never transmitting raw strings or local paths.
5. **Mandatory UID masking on images**: `agent/coastal_samples.py` passes frames through `diagnostics.diagnostic_image(frame, full_frame=True)` to black out the bottom-right player UID rectangle before JPEG encoding and upload.
