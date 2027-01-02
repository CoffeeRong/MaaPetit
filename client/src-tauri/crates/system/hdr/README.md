# Windows 帧流回放

在 `client/src-tauri` 构建带采集功能的客户端。只有设置了输出目录的进程才会录像。

```powershell
cargo build --locked --release -p mxu -p maapetit-hdr --bin mxu --features maapetit-hdr/profile-frames
$env:MAAPETIT_PROFILE_FRAMES = (New-Item -ItemType Directory -Force "$env:TEMP/maapetit-frames").FullName
```

在同一终端按项目开发流程启动这个构建。完成后用
`Remove-Item Env:MAAPETIT_PROFILE_FRAMES` 关闭后续进程的录像。

每个共享帧流订阅有独立目录，包含连续 JPEG 流 `frames.mjpg` 和索引
`frames.tsv`。编码线程排空并关闭文件之前，索引名为 `frames.part`。
首行是宽、高和 QPC 频率。后续各行按空白分隔，依次记录

1. 成功发布的帧序号，从 1 开始。序号跳跃表示录像跟不上，业务取帧继续。
2. WGC SystemRelativeTime，单位 100 ns。用它与 Python 收到的时间戳关联。
3. 进入录像复制前的 QPC。
4. 复制结束的 QPC。
5. 后台完成编码和缓冲写入的 QPC，包含排队时间。
6. JPEG 字节数，按索引顺序从流中读取。

像素取自 GPU 缩放和颜色转换后的 BGR 缓冲区。每次录制增加一次同步复制，
编码线程最多占用两张独立图像。回放只能解释程序拿到的帧，无法独立观测游戏
何时首次响应，也不涵盖普通控制器截图、桌面、客户端或调用栈。
底部 10% 在编码前涂黑，其他位置仍可能含有个人信息。请在分享前检查。
