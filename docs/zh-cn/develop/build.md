# 本地构建与打包

本文说明 MaaPetit 在 Windows x64 下的开发环境准备、`scripts/build.ps1` 各构建动作、本机客户端热同步、锁定依赖与许可证打包规则。GitHub Actions 自动发版、增量补丁生成与多线路镜像同步流程见 [测试、CI 与发布](testing-and-ci.md)。

## 构建环境要求

- **操作系统**：Windows 10 / 11 x64。
- **Node.js**：固定为 **`24.13.0`**，版本记录在根目录 `.node-version` 中（`scripts/build.ps1` 会在编译前严格比对 `node --version`）。
- **pnpm**：固定为 **`10.28.0`**，由 `client/package.json` 的 `packageManager` 字段（含 SHA-512 校验串）锁定。构建脚本通过 `npm` 将该版本直接安装到 `.build/build-tools/` 并在后续构建中复用，无需全局手动安装；前端依赖安装强制启用 `--frozen-lockfile`（冻结 `client/pnpm-lock.yaml`）。
- **Rust**：固定为 **`1.99.0`**，由根目录 `rust-toolchain.toml` 锁定。安装 Rust 时须选择 `x86_64-pc-windows-msvc` 工具链；构建桌面端时强制使用 `Cargo.lock` 与 `--locked`。若仓库 `.build/cargo/bin/cargo.exe` 存在局部工具链，构建脚本会临时切换 `CARGO_HOME` 与 `RUSTUP_HOME` 至 `.build/` 下，运行结束后恢复原环境变量，不改动系统 `PATH`。
- **C++ 编译工具链**：Visual Studio 2022 或 Visual Studio Build Tools 2022，勾选「使用 C++ 的桌面开发」工作负载及 Windows 10/11 SDK。
- **Python**：构建主机需安装 Python **`3.11` 或更高版本**（仅调用标准库执行校验与组装脚本）；打包产出的便携运行包则使用独立下载的嵌入式 Python **`3.12.10`**。
- **终端与网络**：PowerShell（推荐使用 PowerShell 7 `pwsh`，也兼容系统自带的 `powershell`），并具备访问 `registry.npmjs.org`、`crates.io`、`files.pythonhosted.org`、`www.python.org` 与 `github.com` 的网络连接。

> [!TIP]
> HDR 截图模块的 `hdr_tonemap.hlsl`（`cs_5_0`）采用运行时通过 `libloading` 动态加载系统 `d3dcompiler_47.dll` 编译的方案，零新增 Rust crate，构建主机无需额外配置离线 `fxc.exe` 路径。

## 使用 `scripts/build.ps1` 构建

所有构建操作均在仓库根目录通过 `scripts/build.ps1` 驱动。

### 动作与参数总览

| 参数 | 可选值 / 默认值 | 用途 |
| --- | --- | --- |
| `-Action` | `Package`（默认）、`Check`、`Runtime`、`Build`、`Local` | 指定要执行的构建阶段 |
| `-Python` | 默认 `'python'` | 指定构建主机使用的 Python 3.11+ 可执行文件路径（例如已装好运行目录的 `F:/MaaPetit/python/python.exe`） |
| `-ClientCache` | 默认空字符串 | `Package` 模式下若指定预编译客户端缓存目录且校验通过，则跳过前端与 Rust 编译直接组装运行包 |
| `-SaveClientCache` | 默认空字符串 | `Package` 编译成功后将桌面客户端二进制与许可证元数据写入指定缓存目录 |
| `-PnpmStore` | 默认空字符串 | 覆盖 `pnpm install --store-dir` 路径（相对路径基于仓库根目录解析，便于 CI 缓存） |

### 1. 从干净源码完整打包（`-Action Package`）

在仓库根目录运行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Package
```

脚本按顺序执行以下步骤：

1. 验证主机 Python 版本 `>= 3.11`，调用 `python scripts/release.py check` 核对源码清单、三端版本号、JSON/Python 语法与 OCR 模型 SHA-256。
2. 核对 Node.js `v24.13.0` 与 pnpm `10.28.0`，在 `client/` 下执行 `pnpm install --frozen-lockfile` 与 `pnpm build:app`（调用 `tauri build --no-bundle -- --locked`）。
3. 按 `build/runtime.lock.json` 从锁定地址下载嵌入式 Python `3.12.10`、MaaFramework SDK `5.14.2` 及全部 Windows x64 Python wheels，逐个核对 SHA-256（下载缓存保存在 `.build/downloads/`）。
4. 组装临时运行环境目录 `.build/runtime-<随机GUID>/`，在真实内嵌 Python 下执行 Agent 模块导入与 MaaFramework 资源加载自检（`verify-runtime`），收集第三方依赖许可证。
5. 在 `artifacts/` 下产出运行包、源码包、可选传统安装包与校验清单：
   - `artifacts/MaaPetit-v<interface版本>-win-x86_64.zip`：开箱即用的 Windows x64 便携运行包。
   - `artifacts/MaaPetit-v<interface版本>-win-x86_64-setup.exe`：NSIS 3 传统安装向导（编译器可用时）。
   - `artifacts/MaaPetit-v<interface版本>-source.zip`：对应版本的完整公开源码与构建脚本包。
   - `artifacts/MaaPetit-v<interface版本>-SHA256SUMS.txt`：上述产物的 SHA-256 校验清单。

### 2. 仅校验源码与清单（`-Action Check`）

```powershell
python scripts/release.py check
# 或通过构建脚本调用：
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Check
```

用于提交前快速核对锁文件一致性、版本号、JSON 格式与 Python 编译语法，不下载依赖也不启动编译。

### 3. 仅准备并验证运行环境（`-Action Runtime`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Runtime
```

跳过 Node.js 与 Rust 客户端编译，仅下载展开 `.build/runtime-<随机GUID>/` 并执行 Python Agent 导入与 MaaFramework 资源加载验证，适合单独调试 Python 依赖或流水线资源问题。

### 4. 仅编译桌面客户端（`-Action Build`）

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Build
```

完成源码检查后编译前端（产物位于 `client/dist/`）与 Rust Tauri 可执行文件（产物位于 `client/src-tauri/target/release/mxu.exe`），不下载 Python 运行时也不生成压缩包。

### 5. 编译并同步本机桌面程序（`-Action Local`）

当你在本地解压了运行环境并直接在仓库根目录调试桌面程序时，运行：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1 -Action Local -Python F:/MaaPetit/python/python.exe
```

`Local` 在完成客户端编译后会执行 `Update-LocalClient` 安全替换流程：

1. 读取编译产物 `client/src-tauri/target/release/mxu.exe` 的 PE 文件属性 `VersionInfo.ProductVersion`，确认与 `client/package.json` 的 `version` 完全一致；不一致则拒绝替换。
2. 检查系统中是否有正在运行的 `MaaPetit.exe` 进程；若客户端未关闭，立即报错停止并保留编译产物，提示先退出客户端再重跑。
3. 比对新产物与根目录现有 `MaaPetit.exe` 的 SHA-256；哈希相同时直接跳过。
4. 将旧版 `MaaPetit.exe` 备份至 `.build/client-backups/<yyyyMMdd-HHmmss-GUID>/MaaPetit.exe`，复制新程序覆盖根目录 `MaaPetit.exe`，并再次核对目标文件的 SHA-256。

同一批前端或 Rust 修改只需运行一次 `Local` 同步即可。单独运行 `pnpm --dir client run build` 仅更新 `client/dist/`，桌面可执行程序须通过 `Local` 更新。

## 版本号与目录隔离规范

- **双轨版本号**：应用项目版本定义在根目录 `interface.json` 的 `version` 字段（如 `0.1.19-beta.1`）；桌面客户端二进制版本定义在 `client/package.json`、`client/src-tauri/Cargo.toml` 和 `client/src-tauri/tauri.conf.json` 三处（如 `2.7.1-maapetit.17`），三个客户端文件中的版本号必须完全一致。
- **构建缓存与诊断日志**：`.build/` 与 `artifacts/` 均已列入 `.gitignore`。`scripts/release.py` 强制限制所有构建输出路径必须位于 `.build/` 或 `artifacts/` 的子目录内，防止污染源码树。构建工具的 npm 缓存及安装日志保存在 `.build/npm-cache/`，GitHub Actions 构建失败时会自动上传 `.build/npm-cache/_logs/*.log` 为 `MaaPetit-build-npm-logs` 附件（保留 7 天）供排障。

## 运行时依赖锁与模型锁

### Python 与 MaaFramework 锁定（`build/runtime.lock.json`）

`build/runtime.lock.json` 固定了 `windows-x86_64` 运行包所需的全部二进制下载地址、精确版本与 SHA-256：

- CPython 嵌入式包：`python-3.12.10-embed-amd64.zip`
- MaaFramework 原生 SDK：`MAA-win-x86_64-v5.14.2.zip`
- 6 个预编译 Python wheels：`maafw==5.14.2`、`MaaAgentBinary==1.0.1`、`numpy==1.26.4`、`opencv-python==4.10.0.84`、`scipy==1.13.1`、`StrEnum==0.4.15`

根目录 `requirements.txt` 声明同一组包名与版本，`requirements.lock` 记录同一组版本与 `--hash=sha256:...`。`scripts/release.py` 在打包时校验完 SHA-256 后直接把 wheel 解压展开进嵌入式 Python 环境，运行包内无需安装 `pip`，也无需在用户机器上联网拉取依赖。更新任何 Python 依赖时，必须同步更新 `build/runtime.lock.json`、`requirements.txt` 与 `requirements.lock`。

### OCR 模型锁定（`build/resource-models.lock.json`）

`resource/model/ocr/` 下的 PP-OCRv6 small 模型（`det.onnx`、`rec.onnx`）与字符字典（`keys.txt`）取自 `MaaCommonAssets`，由 `build/resource-models.lock.json` 锁定精确字节大小和 SHA-256。更换或微调 OCR 模型时，须同步更新 `build/resource-models.lock.json` 的来源、大小、哈希值以及根目录 `THIRD_PARTY_NOTICES.md`。

## 许可证收集与目标机器环境

- **许可证自动归档**：打包脚本在生成运行包时，会完整保留嵌入式 Python 及各 wheel 自带的 `*.dist-info` 许可文件、MaaFramework SDK 许可证、`licenses/` 目录与 `THIRD_PARTY_NOTICES.md`，并自动扫描已安装的前端 npm 包以及本次构建用到的 Rust crates 许可文件，统一写入运行包的 `licenses/dependencies/` 目录及清单文件。
- **目标系统运行库**：桌面端复用 Windows 系统已安装的 Microsoft Edge WebView2 运行时（缺失时客户端启动会引导下载），并要求用户系统具备 Microsoft Visual C++ 2015-2022 Redistributable (x64)。`verify-runtime` 仅在构建机核对模块导入与资源加载，正式发版前仍应在干净的 Windows x64 环境中完成启动、连接和游戏内实机任务验收。

## 源码公开范围与开源许可

源码包（`*-source.zip`）完整收录 `agent/`、`ai/`、`client/`、`resource/`、`tasks/`、`options/`、`docs/`、`build/`、`scripts/`、`tests/`、`licenses/`、`.github/` 目录，以及根目录 `interface.json`、版本锁定文件、构建配置、说明文档和许可证文件。

- 运行 `python scripts/release.py check` 或打包流程时，脚本会自动排除 `node_modules`、`target`、`dist`、`__pycache__` 等生成物，并按 `LOCAL_HELPER_PATTERNS` 过滤开发者个人本地 AI 工具目录或临时规则文件（公开给用户使用的 `ai/` 目录除外），在 `.build/source-files.txt` 输出最终纳入校验和公开的文件列表供核对。
- MaaPetit 自身源码采用 **AGPL-3.0-only** 许可证发布，全文见仓库根目录 `LICENSE`，上游框架（MXU、MaaFramework 等）许可原文保存在 `licenses/`。游戏相关视觉素材与 PP-OCRv6 模型的许可独立于代码许可证，详见 `THIRD_PARTY_NOTICES.md`。

## NSIS 3 传统安装包与静默更新

`./scripts/build.ps1 -Action Package -InstallerMode Required` 要求 NSIS 3，`Auto`（默认）在编译器可用时生成安装器，不可用时明确跳过；`Skip` 仅构建 ZIP。对应 Python 参数为 `python scripts/release.py package --installer auto|required|skip`。

> 卸载使用安装时生成的静态文件白名单。软件内 ZIP 或增量更新新增的文件可能在卸载后残留，这是为避免误删用户文件的安全取舍。

已有 ZIP 或干净 staged 目录可单独编包：`python scripts/release.py installer --input artifacts/MaaPetit-v<版本>-win-x86_64.zip`。编译器按 `MAAPETIT_MAKENSIS`、PATH、`NSISDIR`、Program Files 与 `.build/nsis/*/makensis.exe` 查找，脚本不会安装全局软件。GitHub Actions Windows 2022 使用 `Auto`：找到 NSIS 时记录版本并构建安装器，未找到时跳过可选安装器；发布时安装器一并进入 SHA256SUMS 校验。

安装器使用每用户权限，默认目录为 `%LOCALAPPDATA%\Programs\MaaPetit`；拒绝磁盘根目录、Temp、Program Files 与 Windows 目录。覆盖升级保留 `config/`、`cache/`、`logs/`、`debug/`，卸载默认也保留用户数据（静默 `/S` 不删除用户数据）。安装前须关闭 MaaPetit；安装向导支持简体中文与英文。

自动更新默认每 30 分钟静默检查并下载，可在设置中关闭或选择 15/30/60/360 分钟。顶栏进度环只展示下载状态，就绪后变为下载箭头；点击箭头且无任务运行时才应用并重启。软件内更新始终优先 ZIP/增量补丁，不能把 setup.exe 当成补丁。升级后交互启动显示本次更新日志；首次安装与无人值守自启动不会弹出。
