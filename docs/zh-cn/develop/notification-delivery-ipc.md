# 外部通知投递 IPC v2

投递接口为每个渠道返回一份结果。调用方根据 `status` 判断受理状态，根据 `phase`、`currentSegment` 和 `safeErrorCode` 定位问题。事件触发、接收方选择和任务归属见[通知系统架构](notification-architecture.md)。

## 桌面命令与 Web 路由

| 桌面命令 | 参数与返回值 | 调用边界 |
| --- | --- | --- |
| `send_external_notifications_v2` | 传入 `configs`、`title`、`content`，按输入数组顺序返回 `ChannelDeliveryResult[]` | 直接投递指定渠道。调用本身不会创建自动通知计划或历史记录 |
| `test_external_notification_v2` | 传入 `config` 和可选的 `locale`，返回一个 `ChannelDeliveryResult` | 宿主生成固定测试文本，缺省使用简体中文。通过宿主测试入口写入 `tests` 列表 |
| `notification_delivery_history` | 无参数，返回 `NotificationHistorySnapshot` | 仅桌面主窗口可调用。查询当前数据目录的宿主记录 |

命令注册和窗口校验见 `client/src-tauri/src/commands/core_bridge.rs`。涉及 `clawbotLive` 的调用要求桌面主窗口且未启用 `VITE_CLAWBOT_LAB=1`。窗口检查失败时命令直接报错，调用方不会收到逐渠道结果。

已授权的 Web 客户端可通过 `GET /api/notifications/history` 查询历史，通过 `POST /api/notifications/test` 测试请求中提供的完整配置。测试接口不会补入已保存的凭据，传入 `clawbotLive` 返回 HTTP 403。对应适配器位于 `maapetit-web/src/notifications.rs`。

旧批量命令 `send_external_notifications` 只返回 `id`、`type`、`success` 和 `error`。旧测试命令 `test_external_notification` 接受自定义标题和正文，返回成功或错误，拒绝 `clawbotLive`。微信测试应使用固定样例的 v2 命令。

## 渠道配置与受理依据

`NotificationConfig` 使用字符串 `id` 和 `type` 标识目标，其余字段按类型读取。包含尚未解密的密文字段时，投递层会在发送前拒绝请求。

| `type` | 输入 | 判定 |
| --- | --- | --- |
| `customWebhook` | `url`、可选的 `headers` 和 `body` 模板 | POST 返回 HTTP 2xx 即视为接口受理，不推断下游处理结果 |
| `qqBot` | `appId`、`appSecret`、`userOpenid`。`format` 为 `markdown` 时使用 `qqMarkdown` | 逐段检查 HTTP 状态和 JSON 回执，只在当前段确认后发送下一段 |
| `clawbotLive` | 自动投递使用宿主捕获的绑定与授权代次，测试使用当前绑定 ID。令牌保存在本机凭据库 | 候选成功仍需用户确认。超时、响应中断或无法解析时保留未知状态 |

QQ 受理要求 HTTP 2xx 和有效的 UTF-8 JSON 对象。`id` 必须是非空字符串，`timestamp` 必须是非空字符串或有符号 64 位整数。`code`、`retcode`、`errcode`、`errno` 可省略，存在时必须是整数 `0` 或字符串 `"0"`。回执关键字段重复会导致结果无法确认。

没有有效消息 ID 且错误码明确、一致并属于实现识别的拒收码时，QQ 才能判为明确拒收。失效令牌从缓存移除，下次发送重新获取。微信的候选响应、授权撤销和绑定变更分别处理，失效回执只能暂停与该请求匹配的绑定。

## 单渠道返回结构

| 字段 | 类型与约定 |
| --- | --- |
| `id`、`type` | 字符串，来自本次投递目标。与历史记录中的脱敏 ID 分开使用 |
| `success`、`error` | 布尔值和可空字符串。只有 `accepted` 时 `success` 为 `true` 且 `error` 为 `null`。其余结果提供可展示的摘要 |
| `status` | `accepted`、`failed`、`partial`、`unknown`、`not_attempted` |
| `phase` | 从 `validation` 开始。其余值为 `token`、`connect`、`send`、`response`、`finished`。`connect` 表示本地已准备发起请求 |
| `acceptedSegments`、`totalSegments` | 已受理段数初值为 `0`。确定总段数前 `totalSegments` 为 `null` |
| `currentSegment` | 对象。`index` 从 `1` 开始，准备首段前为 `null`。`state` 初值为 `not_started`，另有 `in_flight`、`accepted`、`rejected`、`unknown` |
| `safeErrorCode` | 可空字符串。客户端按错误码分类，避免解析本地化错误文本 |

`DeliveryProgress::snapshot` 按以下顺序确定结果。

1. 仍有在途段时将该段和渠道都记为 `unknown`。
2. 所有段均已受理时记为 `accepted`。
3. 已有部分受理、其余段未全部受理且没有在途段时记为 `partial`。
4. 没有受理段且存在明确的非截止错误时记为 `failed`，包括校验失败和明确拒收。
5. 其余情况记为 `not_attempted`，例如获取令牌时已到截止时间，消息请求尚未发出。

例如 QQ 已受理第一段，第二段响应丢失，返回结果中的关键字段如下。若第二段被明确拒收，`status` 才是 `partial`。

```json
{
  "status": "unknown",
  "success": false,
  "acceptedSegments": 1,
  "totalSegments": 2,
  "currentSegment": { "index": 2, "state": "unknown" }
}
```

### 安全错误码

| 类别 | `safeErrorCode` |
| --- | --- |
| 配置与初始化 | `invalid_config`、`invalid_url`、`client_init`、`token_failed` |
| 网络与生命周期 | `deadline`、`request_failed`、`response_read_failed`、`interrupted` |
| Webhook 和 QQ | `webhook_http_error`、`qq_rejected`、`qq_response_unconfirmed` |
| 微信待核对 | `weixin_candidate` 表示候选成功，`weixin_unconfirmed` 表示无法确认响应，两者均为 `unknown` |
| 微信授权或拒收 | `weixin_changed` 表示绑定或授权变化，`weixin_revoked` 表示授权失效，`weixin_rejected` 表示明确拒收 |

### 截止时间

批次总时限为 60 秒。QQ 从渠道启动起最多 45 秒，且不能超过批次截止时间。获取令牌和发送每段消息各有最多 15 秒，消息请求的预算包含读取响应体。批次截止后先取消并等待剩余任务退出，再收集回执。

> [!WARNING]
> 本地取消不能撤回已发出的请求。`unknown` 和 `partial` 都可能已有内容到达接收端。不要据此自动重发整批。`accepted` 只说明接口已受理，不能证明设备已展示或用户已读。

## 桌面订阅命令

主窗口通过 `subscription_notification_available` 查询当前是否存在可用接收方。查询不占用计划。实际提交分三步。

1. `begin_subscription_notification({ kind })` 支持 `shopping`、`vegetablePrice` 和 `starOrder`。每类最多一个待处理计划。成功时返回 `token`、`requestId` 和 `recipients`，无可用目标或该类已占用时返回 `null`。
2. `submit_subscription_notification({ token, title, body })` 在 240 秒内领取一次计划。令牌无效、已过期或已领取时返回空数组。领取后保留该类占位最多 120 秒，供投递和本地状态保存使用。返回结果按目标 ID 和类型匹配，不能按数组下标推断原接收方。
3. 在清理路径调用 `cancel_subscription_notification({ token })` 释放占位。计划在提交前被取消时不发送。清理动作无法撤回已出站请求。

## 投递历史与故障定位

`NotificationHistorySnapshot` 包含 `automatic` 和 `tests` 两个列表。每个列表在宿主进程中最多保留 100 个请求，查询时按数据目录过滤。每个请求最多记录 64 个渠道，超出的数量写入 `omittedChannels`，不限制实际发送数量。宿主重启后历史清空。

- 通过 `requestId` 关联开始和结束。`runId` 可以为 `null`。`source` 的取值见[通知系统架构](notification-architecture.md)。`startedAt` 和 `finishedAt` 使用 Unix 毫秒时间戳，进行中的 `finishedAt` 为 `null`。
- `channels` 的每一项包含进程内散列的 `id`、`type` 及已有的投递证据。未知类型归为 `other`。历史不保存标题、正文、原始响应、`success` 或 `error`。尚未收到证据时可以没有 `status`。
- 正常结束时，原候选目标缺少结果会补为 `not_attempted`。跟踪过程被中断时，缺失证据记为 `unknown` 和 `interrupted`。迟到回执不能重建已淘汰的记录。

| 现象 | 检查顺序 |
| --- | --- |
| 有运行记录，没有自动通知 | 核对事件条件、接收方资格、退出分支、当前宿主与数据目录，以及记录是否已被淘汰 |
| 有目标，没有状态 | 先看 `finishedAt`。若已结束，检查是否被发送前复核排除，或已达到截止时间 |
| 当前客户端显示的信息少于预期 | `useNotificationHistory.ts` 在页面可见时每 15 秒刷新。主机缺少命令或返回 404 时才回退到 `LatestDelivery`，旧视图不含宿主自动报告。401 或 403 时检查授权 |
| 提示已受理，设备未显示 | 核对渠道、分段计数和接收端。微信若返回候选成功，仍按待确认处理 |

实现见 `maapetit-notification/src/lib.rs` 和 `maapetit-app/src/delivery_history.rs`。前端类型见 `client/src/types/notificationDelivery.ts`。
