use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

/// 占位前端页面，在关闭 `debug_assertions` 且未运行 `pnpm build` 时满足 `rust-embed` 目录校验。
const PLACEHOLDER_INDEX_HTML: &str =
    "<!DOCTYPE html><html><body>Frontend not built. Run <code>pnpm build</code> first.</body></html>";

fn main() {
    println!("cargo:rerun-if-changed=build.rs");

    // 本 crate 的 `src/frontend.rs` 仅在 `#[cfg(not(debug_assertions))]` 下编译 `RustEmbed`，
    // 默认 debug profile 走 Vite 反向代理，本脚本无需监听 `../../../dist` 或创建占位文件
    // （根 `mxu` crate 的 `frontendDist` 仍由 `tauri-build` 独立管理）。
    if std::env::var_os("CARGO_CFG_DEBUG_ASSERTIONS").is_some() {
        return;
    }

    // `rust-embed` 在编译期要求目录存在；与 `mxu/build.rs` 并行执行时通过
    // `create_dir_all` + `create_new(true)` 原子创建占位 `index.html`，
    // 避免 Windows 并发截断写入竞争，也不会覆盖真实前端构建产物。
    let dist_dir = Path::new("../../../dist");
    let _ = fs::create_dir_all(dist_dir);
    if let Ok(mut file) = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dist_dir.join("index.html"))
    {
        let _ = file.write_all(PLACEHOLDER_INDEX_HTML.as_bytes());
    }

    println!("cargo:rerun-if-changed=../../../dist");
}
