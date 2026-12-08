//! 外部通知发送（移植自 MAA 外部通知设置的发送层设计）
//!
//! 每个渠道实现同一个 `send` 入口，分发命令并发逐渠道发送、隔离失败：
//! 单个渠道出错不影响其他渠道，结果逐条按配置顺序返回前端。
//! 各渠道的地址 / 令牌常内嵌密钥，错误信息一律不带 URL（沿用 `send_run_webhook` 的口径），
//! 也不回显请求头与请求体内容。
//!
//! 并发与超时策略（三个层级，不要混淆）：
//! - 单次 HTTP 请求超时 15 秒（reqwest 客户端超时，约束每一次请求）；
//! - 单渠道内部截止：QQ 分段发送为 45 秒（多段逐段发时累计约束，见 QQ 一节）；
//! - 批量总超时 60 秒：渠道间并发发送（JoinSet 汇总），到期后未完成的渠道任务被
//!   统一取消（abort_all），不会在后台继续发送；被取消的渠道以「总超时」记为失败。
//!
//! QQ 渠道走腾讯官方为 OpenClaw 生态提供的「扫码绑定个人机器人」通道（见 qq_bot 一节）：
//! 普通开放平台机器人的主动推送已于 2025-04-21 下线，但扫码绑定的个人机器人对绑定者
//! （须先加为 QQ 好友）主动私聊是该通道的设计能力，AUTO-MAS 的同名渠道即按此实现。

use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{LazyLock, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

/// 单次 HTTP 请求超时（秒）：约束每一次 HTTP 请求，而非整个渠道的累计耗时
const CHANNEL_TIMEOUT_SECS: u64 = 15;
/// 批量发送总超时（秒）：到期后未完成的渠道任务被统一取消，不会后台继续发送
const TOTAL_TIMEOUT_SECS: u64 = 60;
/// QQ 分段发送的渠道内部截止（秒）：须小于批量总超时，超限的分段直接放弃
const QQ_SEND_DEADLINE_SECS: u64 = 45;

/// 前端外部通知配置（与 TS `ExternalNotificationConfig` 联合类型对应，扁平结构 + type 判别）
#[derive(Debug, Clone, Deserialize)]
pub struct NotificationConfig {
    pub id: String,
    #[serde(rename = "type")]
    pub kind: String,
    // customWebhook / legacyWebhook
    pub url: Option<String>,
    pub headers: Option<String>,
    pub body: Option<String>,
    // qqBot（扫码绑定后回填）
    #[serde(rename = "appId")]
    pub app_id: Option<String>,
    #[serde(rename = "appSecret")]
    pub app_secret: Option<String>,
    #[serde(rename = "userOpenid")]
    pub user_openid: Option<String>,
}

/// 单个渠道的发送结果
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct NotificationChannelResult {
    pub id: String,
    #[serde(rename = "type")]
    pub kind: String,
    pub success: bool,
    pub error: Option<String>,
}

fn http_client(timeout_secs: u64) -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .timeout(Duration::from_secs(timeout_secs))
        .build()
        .map_err(|error| error.without_url().to_string())
}

fn ensure_http_url(url: &str) -> Result<(), String> {
    if url.starts_with("https://") || url.starts_with("http://") {
        Ok(())
    } else {
        Err("地址需要以 http:// 或 https:// 开头".to_string())
    }
}

fn status_error(status: reqwest::StatusCode) -> String {
    format!("服务返回 {}", status.as_u16())
}

/// 旧版运行结果推送：GET 请求，{title} / {content} 占位符做 URL 编码后替换（与旧行为一致）
async fn send_legacy_webhook(
    config: &NotificationConfig,
    title: &str,
    content: &str,
) -> Result<(), String> {
    let template = config.url.as_deref().unwrap_or("").trim();
    if template.is_empty() {
        return Err("推送地址为空".to_string());
    }
    ensure_http_url(template)?;
    let url = template
        .replace("{title}", &urlencoding::encode(title))
        .replace("{content}", &urlencoding::encode(content));
    let response = http_client(CHANNEL_TIMEOUT_SECS)?
        .get(&url)
        .send()
        .await
        .map_err(|error| error.without_url().to_string())?;
    if response.status().is_success() {
        Ok(())
    } else {
        Err(status_error(response.status()))
    }
}

/// 把标题 / 内容嵌入 JSON 字符串字面量时的转义：用 serde_json 生成字符串表示再去掉外层引号，
/// 覆盖引号、反斜杠、Tab、CR、LF 及其他控制字符，且保留原始换行语义（\r 不丢弃）。
fn escape_json_string(value: &str) -> String {
    let serialized = serde_json::to_string(value).unwrap_or_else(|_| "\"\"".to_string());
    serialized
        .strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .unwrap_or("")
        .to_string()
}

/// 检查模板中所有占位符是否都位于 JSON 字符串字面量内（跟踪引号与转义状态）。
/// 占位符值是按 JSON 字符串内容转义的，放在字符串外会改变 JSON 结构或类型，一律拒绝。
fn placeholders_inside_strings(template: &str) -> bool {
    let bytes = template.as_bytes();
    let mut in_string = false;
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'\\' if in_string => {
                i += 2;
                continue;
            }
            b'"' => in_string = !in_string,
            b'{' if !in_string => {
                for placeholder in ["{title}", "{content}", "{time}"] {
                    if template[i..].starts_with(placeholder) {
                        return false;
                    }
                }
            }
            _ => {}
        }
        i += 1;
    }
    true
}

const PLACEHOLDER_SENTINELS: [(&str, &str); 3] = [
    ("{title}", "__MXU_PH_TITLE__"),
    ("{content}", "__MXU_PH_CONTENT__"),
    ("{time}", "__MXU_PH_TIME__"),
];

/// 单次扫描替换占位符：只替换模板中原本出现的占位符，已插入的值不再被扫描，
/// 避免标题 / 正文里恰好含有「{time}」等字样时被二次替换。
fn substitute_placeholders(template: &str, values: &[(&str, String)]) -> String {
    let mut rendered = String::with_capacity(template.len());
    let mut rest = template;
    while !rest.is_empty() {
        let mut matched = false;
        for (placeholder, value) in values {
            if let Some(tail) = rest.strip_prefix(placeholder) {
                rendered.push_str(value);
                rest = tail;
                matched = true;
                break;
            }
        }
        if matched {
            continue;
        }
        let ch_len = rest.chars().next().map_or(1, |c| c.len_utf8());
        rendered.push_str(&rest[..ch_len]);
        rest = &rest[ch_len..];
    }
    rendered
}

/// 占位符不得位于 JSON 键名中：先用哨兵值渲染并解析模板，任一键名包含哨兵即拒绝。
/// 探针解析失败（模板本身结构不合法）时不在此处报错，交给最终 JSON 校验给出统一错误。
fn placeholders_not_in_keys(template: &str) -> bool {
    let values: Vec<(&str, String)> = PLACEHOLDER_SENTINELS
        .iter()
        .map(|(placeholder, sentinel)| (*placeholder, sentinel.to_string()))
        .collect();
    let probe = substitute_placeholders(template, &values);
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&probe) else {
        return true;
    };
    fn key_contains_sentinel(value: &serde_json::Value) -> bool {
        match value {
            serde_json::Value::Object(map) => map.iter().any(|(key, child)| {
                PLACEHOLDER_SENTINELS
                    .iter()
                    .any(|(_, sentinel)| key.contains(sentinel))
                    || key_contains_sentinel(child)
            }),
            serde_json::Value::Array(items) => items.iter().any(key_contains_sentinel),
            _ => false,
        }
    }
    !key_contains_sentinel(&parsed)
}

/// 渲染 CustomWebhook 请求体：替换 {title} / {content} / {time} 后校验整体是合法 JSON。
/// 模板约定：占位符必须位于 JSON 字符串值内（不能位于键名或字符串外）；替换后不是
/// 合法 JSON 时拒绝发送并报错，错误信息不回显请求体内容（可能内嵌凭据）。
fn render_custom_body(
    body_template: &str,
    title: &str,
    content: &str,
    time: &str,
) -> Result<String, String> {
    if !placeholders_inside_strings(body_template) {
        return Err("请求体模板中的占位符必须位于 JSON 字符串值内".to_string());
    }
    if !placeholders_not_in_keys(body_template) {
        return Err("请求体模板中的占位符不能位于 JSON 键名中".to_string());
    }
    let body = substitute_placeholders(
        body_template,
        &[
            ("{title}", escape_json_string(title)),
            ("{content}", escape_json_string(content)),
            ("{time}", time.to_string()),
        ],
    );
    if serde_json::from_str::<serde_json::Value>(&body).is_err() {
        return Err("请求体模板替换后不是合法 JSON，请检查模板".to_string());
    }
    Ok(body)
}

/// 解析 CustomWebhook 请求头（每行「名称: 值」）。
/// 非法行、空名称、重复名称（不区分大小写）都明确报错，只报行号 / 头名称，不回显头的值。
fn parse_custom_headers(
    headers: &str,
) -> Result<Vec<(reqwest::header::HeaderName, reqwest::header::HeaderValue)>, String> {
    let mut parsed = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for (index, line) in headers.lines().enumerate() {
        let line_no = index + 1;
        if line.trim().is_empty() {
            continue;
        }
        let mut parts = line.splitn(2, ':');
        let (Some(name), Some(value)) = (parts.next(), parts.next()) else {
            return Err(format!("请求头第 {line_no} 行格式无效（应为「名称: 值」）"));
        };
        let name = name.trim();
        let name_parsed = reqwest::header::HeaderName::from_bytes(name.as_bytes())
            .map_err(|_| format!("请求头第 {line_no} 行名称无效"))?;
        if !seen.insert(name.to_ascii_lowercase()) {
            return Err(format!("请求头 {name} 重复"));
        }
        let value_parsed = reqwest::header::HeaderValue::from_str(value.trim())
            .map_err(|_| format!("请求头第 {line_no} 行的值无效"))?;
        parsed.push((name_parsed, value_parsed));
    }
    Ok(parsed)
}

/// 自定义 Webhook：POST JSON，Body 模板支持 {title} / {content} / {time}，Headers 每行 "名称: 值"
async fn send_custom_webhook(
    config: &NotificationConfig,
    title: &str,
    content: &str,
) -> Result<(), String> {
    let url = config.url.as_deref().unwrap_or("").trim();
    let body_template = config.body.as_deref().unwrap_or("");
    if url.is_empty() || body_template.trim().is_empty() {
        return Err("Webhook 地址或请求体模板为空".to_string());
    }
    ensure_http_url(url)?;
    let now = chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string();
    let body = render_custom_body(body_template, title, content, &now)?;
    let headers = parse_custom_headers(config.headers.as_deref().unwrap_or(""))?;

    let mut request = http_client(CHANNEL_TIMEOUT_SECS)?.post(url).body(body);
    request = request.header(reqwest::header::CONTENT_TYPE, "application/json");
    for (name, value) in headers {
        request = request.header(name, value);
    }

    let response = request
        .send()
        .await
        .map_err(|error| error.without_url().to_string())?;
    if response.status().is_success() {
        Ok(())
    } else {
        Err(status_error(response.status()))
    }
}

// ---------- QQ 官方机器人（OpenClaw 扫码绑定个人机器人，C2C 私聊） ----------
//
// 机制（与 AUTO-MAS 的 openclaw_qq 渠道同源，2026-12-07 按其源码核实）：
// 绑定走腾讯官方 lite 接口：create_bind_task 下发二维码，poll_bind_result 在扫码确认后
// 返回 bot_appid、AES-256-GCM 加密的 bot_encrypt_secret（用建任务时本地生成的密钥解密）
// 与扫码用户的 user_openid。发送为无入站上下文的主动私聊：POST /v2/users/{openid}/messages，
// 只带递增 msg_seq；前置条件是扫码用户已在 QQ 中添加该机器人为好友（错误码 40054004）。
// 本期只做 C2C 私聊；群聊需网关事件发现 group_openid，后续与 WebSocket 网关一并实现。

const QQ_PORTAL_BASE_URL: &str = "https://q.qq.com";
const QQ_API_BASE_URL: &str = "https://api.sgroup.qq.com";
const QQ_TOKEN_URL: &str = "https://bots.qq.com/app/getAppAccessToken";
const QQ_BIND_TTL: Duration = Duration::from_secs(5 * 60);
const QQ_TEXT_CHUNK_LIMIT: usize = 3800;
const QQ_USER_AGENT: &str = "MaaPetit QQ Official Bot";

struct QqBindSession {
    task_id: String,
    aes_key: [u8; 32],
    created_at: Instant,
}

static QQ_BIND_SESSIONS: LazyLock<Mutex<HashMap<String, QqBindSession>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));
static QQ_MSG_SEQ: AtomicU64 = AtomicU64::new(0);
/// (app_id, access_token, 到期时刻)；绑定凭据变更时按 app_id 不匹配自然失效
static QQ_TOKEN_CACHE: LazyLock<Mutex<Option<(String, String, Instant)>>> =
    LazyLock::new(|| Mutex::new(None));

fn qq_business_code(value: &serde_json::Value) -> Option<i64> {
    ["code", "retcode", "errcode", "errno"].iter().find_map(|name| {
        value.get(name).and_then(|v| {
            v.as_i64()
                .or_else(|| v.as_str().and_then(|s| s.parse().ok()))
        })
    })
}

fn qq_business_message(value: &serde_json::Value) -> String {
    for name in ["message", "msg", "errmsg", "error_description"] {
        if let Some(text) = value.get(name).and_then(|v| v.as_str()) {
            if !text.trim().is_empty() {
                return text.trim().to_string();
            }
        }
    }
    "未知错误".to_string()
}

/// 调用 q.qq.com lite 接口；错误只提取业务码与描述，不回显完整响应（轮询响应含加密凭据）。
async fn qq_portal_request(
    path: &str,
    body: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let response = http_client(CHANNEL_TIMEOUT_SECS)?
        .post(format!("{QQ_PORTAL_BASE_URL}{path}"))
        .header("User-Agent", QQ_USER_AGENT)
        .json(&body)
        .send()
        .await
        .map_err(|error| error.without_url().to_string())?;
    let status = response.status();
    let text = response
        .text()
        .await
        .map_err(|error| error.without_url().to_string())?;
    let value: serde_json::Value =
        serde_json::from_str(&text).map_err(|_| status_error(status))?;
    if !status.is_success() {
        return Err(match qq_business_code(&value) {
            Some(code) => format!(
                "QQ 服务请求失败（错误码 {code}）：{}",
                qq_business_message(&value)
            ),
            None => status_error(status),
        });
    }
    Ok(value)
}

/// 解密扫码绑定返回的客户端密钥：Base64(IV 12 字节 ‖ 密文 ‖ GCM 标签 16 字节)，AES-256-GCM。
fn decrypt_qq_client_secret(encrypted: &str, key: &[u8; 32]) -> Result<String, String> {
    use aes_gcm::aead::{Aead, KeyInit};
    use aes_gcm::{Aes256Gcm, Key, Nonce};
    use base64::{engine::general_purpose::STANDARD, Engine};

    let raw = STANDARD
        .decode(encrypted)
        .map_err(|_| "QQ 登录返回的客户端密钥格式无效".to_string())?;
    if raw.len() <= 12 + 16 {
        return Err("QQ 登录返回的客户端密钥长度无效".to_string());
    }
    let (iv, rest) = raw.split_at(12);
    let (ciphertext, tag) = rest.split_at(rest.len() - 16);
    let mut combined = Vec::with_capacity(ciphertext.len() + tag.len());
    combined.extend_from_slice(ciphertext);
    combined.extend_from_slice(tag);
    let cipher = Aes256Gcm::new(Key::<Aes256Gcm>::from_slice(key));
    let plaintext = cipher
        .decrypt(Nonce::from_slice(iv), combined.as_ref())
        .map_err(|_| "QQ 登录返回的客户端密钥无法解密".to_string())?;
    let secret = String::from_utf8(plaintext)
        .map_err(|_| "QQ 登录返回的客户端密钥编码无效".to_string())?
        .trim()
        .to_string();
    if secret.is_empty() {
        return Err("QQ 登录返回的客户端密钥为空".to_string());
    }
    Ok(secret)
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QqBindStartResult {
    pub session_id: String,
    pub qr_url: String,
    /// 二维码图片（SVG data URL），由 Rust 侧生成，前端直接以 img 展示，避免引入前端二维码库
    pub qr_image: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct QqBindPollResult {
    pub state: String,
    pub message: Option<String>,
    pub app_id: Option<String>,
    pub app_secret: Option<String>,
    pub user_openid: Option<String>,
}

fn qq_poll_result(state: &str, message: Option<String>) -> QqBindPollResult {
    QqBindPollResult {
        state: state.to_string(),
        message,
        app_id: None,
        app_secret: None,
        user_openid: None,
    }
}

fn remove_qq_bind_session(session_id: &str) {
    if let Ok(mut sessions) = QQ_BIND_SESSIONS.lock() {
        sessions.remove(session_id);
    }
}

/// 创建 QQ 扫码绑定任务，返回会话 id 与二维码页面地址（前端渲染二维码并轮询 qq_bind_poll）。
#[tauri::command]
pub async fn qq_bind_start() -> Result<QqBindStartResult, String> {
    use base64::{engine::general_purpose::STANDARD, Engine};

    let mut aes_key = [0u8; 32];
    getrandom::getrandom(&mut aes_key).map_err(|_| "无法生成绑定密钥".to_string())?;
    let value = qq_portal_request(
        "/lite/create_bind_task",
        serde_json::json!({ "key": STANDARD.encode(aes_key) }),
    )
    .await?;
    if let Some(code) = qq_business_code(&value).filter(|code| *code != 0) {
        return Err(format!(
            "QQ 二维码创建失败（错误码 {code}）：{}",
            qq_business_message(&value)
        ));
    }
    let task_id = value
        .get("data")
        .and_then(|data| data.get("task_id"))
        .and_then(|v| v.as_str())
        .filter(|s| !s.is_empty())
        .ok_or_else(|| "QQ 二维码响应缺少绑定任务".to_string())?
        .to_string();

    let mut id_bytes = [0u8; 16];
    getrandom::getrandom(&mut id_bytes).map_err(|_| "无法生成绑定会话".to_string())?;
    let session_id = id_bytes
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>();
    let qr_url = format!(
        "https://q.qq.com/qqbot/openclaw/connect.html?task_id={}&_wv=2",
        urlencoding::encode(&task_id)
    );
    let qr_image = qrcode::QrCode::new(qr_url.as_bytes())
        .map(|code| {
            code.render::<qrcode::render::svg::Color>()
                .min_dimensions(220, 220)
                .build()
        })
        .map(|svg| {
            format!(
                "data:image/svg+xml;base64,{}",
                STANDARD.encode(svg.as_bytes())
            )
        })
        .unwrap_or_default();
    // 单用户桌面端同一时刻只应有一个绑定流程：新建会话即作废全部旧会话，
    // 避免用户关掉设置页 / 反复点绑定后过期会话在内存中累积，也避免旧二维码被继续轮询。
    let mut sessions = QQ_BIND_SESSIONS
        .lock()
        .map_err(|_| "绑定会话锁定失败".to_string())?;
    sessions.clear();
    sessions.insert(
        session_id.clone(),
        QqBindSession {
            task_id,
            aes_key,
            created_at: Instant::now(),
        },
    );
    drop(sessions);
    Ok(QqBindStartResult {
        session_id,
        qr_url,
        qr_image,
    })
}

/// 轮询扫码绑定结果。临时网络错误返回 waiting 让前端继续轮询；
/// state 为 bound 时一次性回传 appId / appSecret / userOpenid，由前端写入渠道配置。
#[tauri::command]
pub async fn qq_bind_poll(session_id: String) -> Result<QqBindPollResult, String> {
    let (task_id, aes_key) = {
        let mut sessions = QQ_BIND_SESSIONS
            .lock()
            .map_err(|_| "绑定会话锁定失败".to_string())?;
        match sessions.get(&session_id) {
            None => {
                return Ok(qq_poll_result(
                    "error",
                    Some("二维码登录会话不存在，请重新生成".to_string()),
                ));
            }
            Some(session) if session.created_at.elapsed() > QQ_BIND_TTL => {
                sessions.remove(&session_id);
                return Ok(qq_poll_result(
                    "expired",
                    Some("二维码已过期，请重新生成".to_string()),
                ));
            }
            Some(session) => (session.task_id.clone(), session.aes_key),
        }
    };

    let value = match qq_portal_request(
        "/lite/poll_bind_result",
        serde_json::json!({ "task_id": task_id }),
    )
    .await
    {
        Ok(value) => value,
        Err(error) => return Ok(qq_poll_result("waiting", Some(error))),
    };
    if let Some(code) = qq_business_code(&value).filter(|code| *code != 0) {
        return Ok(qq_poll_result(
            "error",
            Some(format!(
                "查询 QQ 登录状态失败（错误码 {code}）：{}",
                qq_business_message(&value)
            )),
        ));
    }
    let empty = serde_json::json!({});
    let data = value.get("data").unwrap_or(&empty);
    let status = data.get("status").and_then(|v| {
        v.as_i64()
            .or_else(|| v.as_str().and_then(|s| s.parse().ok()))
    });
    match status {
        Some(2) => {
            let field = |name: &str| {
                data.get(name)
                    .and_then(|v| v.as_str())
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
            };
            let (Some(app_id), Some(encrypted_secret), Some(user_openid)) = (
                field("bot_appid"),
                field("bot_encrypt_secret"),
                field("user_openid"),
            ) else {
                remove_qq_bind_session(&session_id);
                return Ok(qq_poll_result(
                    "error",
                    Some("登录确认响应缺少 QQ 机器人凭据，请重新扫码".to_string()),
                ));
            };
            match decrypt_qq_client_secret(&encrypted_secret, &aes_key) {
                Ok(app_secret) => {
                    remove_qq_bind_session(&session_id);
                    Ok(QqBindPollResult {
                        state: "bound".to_string(),
                        message: None,
                        app_id: Some(app_id),
                        app_secret: Some(app_secret),
                        user_openid: Some(user_openid),
                    })
                }
                Err(error) => {
                    remove_qq_bind_session(&session_id);
                    Ok(qq_poll_result("error", Some(error)))
                }
            }
        }
        Some(1) => Ok(qq_poll_result("scanned", None)),
        Some(3) => {
            remove_qq_bind_session(&session_id);
            Ok(qq_poll_result(
                "expired",
                Some("二维码已过期，请重新生成".to_string()),
            ))
        }
        _ => Ok(qq_poll_result("waiting", None)),
    }
}

fn next_qq_msg_seq() -> u64 {
    (QQ_MSG_SEQ.fetch_add(1, Ordering::SeqCst) % 0xFFFF_FFFF) + 1
}

fn qq_invalidate_token() {
    if let Ok(mut cache) = QQ_TOKEN_CACHE.lock() {
        *cache = None;
    }
}

/// 换取并缓存 access_token（按 expires_in 缓存，提前 60 秒失效）。
async fn qq_access_token(
    client: &reqwest::Client,
    app_id: &str,
    app_secret: &str,
) -> Result<String, String> {
    if let Ok(cache) = QQ_TOKEN_CACHE.lock() {
        if let Some((cached_app, token, expires_at)) = cache.as_ref() {
            if cached_app == app_id && *expires_at > Instant::now() + Duration::from_secs(60) {
                return Ok(token.clone());
            }
        }
    }
    let response = client
        .post(QQ_TOKEN_URL)
        .header("User-Agent", QQ_USER_AGENT)
        .json(&serde_json::json!({ "appId": app_id, "clientSecret": app_secret }))
        .send()
        .await
        .map_err(|error| error.without_url().to_string())?;
    let status = response.status();
    let text = response
        .text()
        .await
        .map_err(|error| error.without_url().to_string())?;
    let value: serde_json::Value =
        serde_json::from_str(&text).map_err(|_| status_error(status))?;
    if let Some(token) = value
        .get("access_token")
        .and_then(|v| v.as_str())
        .filter(|t| !t.is_empty())
    {
        let expires_in = value
            .get("expires_in")
            .and_then(|v| v.as_u64())
            .unwrap_or(7200);
        if let Ok(mut cache) = QQ_TOKEN_CACHE.lock() {
            *cache = Some((
                app_id.to_string(),
                token.to_string(),
                Instant::now() + Duration::from_secs(expires_in),
            ));
        }
        return Ok(token.to_string());
    }
    Err(format!(
        "QQ 官方机器人获取 access_token 失败: {}",
        qq_business_message(&value)
    ))
}

struct QqSendFailure {
    status: u16,
    code: Option<i64>,
    message: String,
}

async fn qq_send_once(
    client: &reqwest::Client,
    token: &str,
    app_id: &str,
    openid: &str,
    body: &serde_json::Value,
) -> Result<(), QqSendFailure> {
    let url = format!(
        "{QQ_API_BASE_URL}/v2/users/{}/messages",
        urlencoding::encode(openid)
    );
    let response = client
        .post(&url)
        .header("Authorization", format!("QQBot {token}"))
        .header("X-Union-Appid", app_id)
        .header("User-Agent", QQ_USER_AGENT)
        .json(body)
        .send()
        .await
        .map_err(|error| QqSendFailure {
            status: 0,
            code: None,
            message: error.without_url().to_string(),
        })?;
    let status = response.status();
    let text = response.text().await.unwrap_or_default();
    let value =
        serde_json::from_str::<serde_json::Value>(&text).unwrap_or(serde_json::json!({}));
    let code = qq_business_code(&value);
    if status.is_success() && matches!(code, None | Some(0)) {
        return Ok(());
    }
    Err(QqSendFailure {
        status: status.as_u16(),
        code,
        message: qq_business_message(&value),
    })
}

/// 发送一段文本：令牌失效刷新重试一次；正文链接被平台审查拒绝时去链接补发一次；
/// 错误码 40054004（未加好友）给出可操作的提示。
async fn send_qq_chunk(
    client: &reqwest::Client,
    app_id: &str,
    app_secret: &str,
    openid: &str,
    text: &str,
) -> Result<(), String> {
    let mut current = text.to_string();
    let mut stripped = false;
    let mut token_refreshed = false;
    loop {
        let token = qq_access_token(client, app_id, app_secret).await?;
        let body = serde_json::json!({
            "content": current,
            "msg_type": 0,
            "msg_seq": next_qq_msg_seq(),
        });
        match qq_send_once(client, &token, app_id, openid, &body).await {
            Ok(()) => return Ok(()),
            Err(failure) => {
                let is_token_error = matches!(failure.status, 401 | 403)
                    || matches!(failure.code, Some(401 | 401001 | 11200 | 11201));
                if is_token_error && !token_refreshed {
                    qq_invalidate_token();
                    token_refreshed = true;
                    continue;
                }
                if failure.code == Some(40054004) {
                    return Err(
                        "QQ 官方机器人发送失败：请先在扫码所用 QQ 中添加该机器人为好友，再重试"
                            .to_string(),
                    );
                }
                let is_url_reject = matches!(failure.code, Some(304003 | 40034028 | 40054010))
                    || failure.message.contains("不允许包含url");
                if is_url_reject && !stripped {
                    current = strip_urls(&current);
                    stripped = true;
                    continue;
                }
                return Err(match failure.code {
                    Some(code) => format!(
                        "QQ 官方机器人发送失败（错误码 {code}）：{}",
                        failure.message
                    ),
                    None => format!("QQ 官方机器人发送失败：{}", failure.message),
                });
            }
        }
    }
}

/// 按字符数分段（优先在后半段的换行处断开），拼接后与原文一致。
fn chunk_text(text: &str, limit: usize) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    if chars.len() <= limit {
        return vec![text.to_string()];
    }
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < chars.len() {
        let mut end = (start + limit).min(chars.len());
        if end < chars.len() {
            if let Some(pos) = chars[start..end].iter().rposition(|&c| c == '\n') {
                if pos > limit / 2 {
                    end = start + pos + 1;
                }
            }
        }
        chunks.push(chars[start..end].iter().collect());
        start = end;
    }
    chunks
}

/// 把正文中的 URL 替换为占位文本（平台审查拒绝含链接正文时的降级重发用）。
/// 前缀匹配只做 ASCII 不区分大小写比较并始终索引原字符串——不能先 to_lowercase 再沿用
/// 原字节索引：Unicode 大小写转换不保证字节长度不变（如 'İ'），会切片越界 panic。
fn strip_urls(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut result = String::with_capacity(text.len());
    let mut i = 0;
    while i < bytes.len() {
        let rest = &bytes[i..];
        let is_url = (rest.len() >= 8 && rest[..8].eq_ignore_ascii_case(b"https://"))
            || (rest.len() >= 7 && rest[..7].eq_ignore_ascii_case(b"http://"))
            || (rest.len() >= 4 && rest[..4].eq_ignore_ascii_case(b"www."));
        if is_url {
            result.push_str("[链接已省略]");
            while i < bytes.len() && !bytes[i].is_ascii_whitespace() {
                i += 1;
            }
        } else {
            // 按 UTF-8 字符边界逐字复制
            let ch_len = text[i..].chars().next().map_or(1, |c| c.len_utf8());
            result.push_str(&text[i..i + ch_len]);
            i += ch_len;
        }
    }
    result
}

/// QQ 官方机器人（扫码绑定个人机器人）：向绑定用户的私聊主动发送，长文分段。
async fn send_qq_bot(
    config: &NotificationConfig,
    title: &str,
    content: &str,
) -> Result<(), String> {
    let app_id = config.app_id.as_deref().unwrap_or("").trim();
    let app_secret = config.app_secret.as_deref().unwrap_or("").trim();
    let openid = config.user_openid.as_deref().unwrap_or("").trim();
    if app_id.is_empty() || app_secret.is_empty() || openid.is_empty() {
        return Err("QQ 机器人尚未绑定，请先在设置中扫码绑定".to_string());
    }
    let client = http_client(CHANNEL_TIMEOUT_SECS)?;
    let message = format!("{title}\n{content}");
    let chunks = chunk_text(&message, QQ_TEXT_CHUNK_LIMIT - 16);
    let total = chunks.len();
    // 分段逐段发送的累计耗时另设渠道内部截止（单次请求 15 秒超时约束不到累计耗时）：
    // 超限直接放弃剩余分段并报错，而不是拖到批量总超时被取消。
    let started = Instant::now();
    for (index, chunk) in chunks.iter().enumerate() {
        if started.elapsed() > Duration::from_secs(QQ_SEND_DEADLINE_SECS) {
            return Err(format!(
                "QQ 官方机器人发送超时：消息共 {total} 段，已发送 {} 段",
                index
            ));
        }
        let text = if total > 1 {
            format!("[{}/{total}]\n{chunk}", index + 1)
        } else {
            chunk.clone()
        };
        send_qq_chunk(&client, app_id, app_secret, openid, &text).await?;
    }
    Ok(())
}

async fn send_one(config: &NotificationConfig, title: &str, content: &str) -> Result<(), String> {
    match config.kind.as_str() {
        "customWebhook" => send_custom_webhook(config, title, content).await,
        "qqBot" => send_qq_bot(config, title, content).await,
        "legacyWebhook" => send_legacy_webhook(config, title, content).await,
        other => Err(format!("不支持的通知渠道类型: {other}")),
    }
}

/// 向全部已配置渠道并发发送一条通知，逐渠道按配置顺序返回结果。
/// 单渠道失败不影响其他渠道；整批受总超时约束：各渠道在 JoinSet 中并发，
/// 到期后 abort_all 统一取消未完成的任务（不会在后台继续发送），被取消的渠道
/// 以「总超时」记为失败。JoinSet 是普通 API，不依赖 tokio macros 特性。
#[tauri::command]
pub async fn send_external_notifications(
    configs: Vec<NotificationConfig>,
    title: String,
    content: String,
) -> Vec<NotificationChannelResult> {
    let mut outcomes: Vec<Option<Result<(), String>>> = configs.iter().map(|_| None).collect();
    let mut join_set = tokio::task::JoinSet::new();
    for (index, config) in configs.iter().enumerate() {
        let config = config.clone();
        let title = title.clone();
        let content = content.clone();
        join_set.spawn(async move {
            let result = send_one(&config, &title, &content).await;
            (index, result)
        });
    }

    let deadline = tokio::time::Instant::now() + Duration::from_secs(TOTAL_TIMEOUT_SECS);
    let mut timed_out = false;
    loop {
        match tokio::time::timeout_at(deadline, join_set.join_next()).await {
            Ok(Some(Ok((index, result)))) => outcomes[index] = Some(result),
            // 渠道任务异常终止（panic）：结果留空，按下方规则标注
            Ok(Some(Err(_))) => {}
            Ok(None) => break,
            Err(_) => {
                timed_out = true;
                join_set.abort_all();
                break;
            }
        }
    }

    configs
        .iter()
        .enumerate()
        .map(|(index, config)| {
            let (success, error) = match &outcomes[index] {
                Some(Ok(())) => (true, None),
                Some(Err(error)) => (false, Some(error.clone())),
                None if timed_out => (false, Some("通知发送总超时".to_string())),
                None => (false, Some("通知发送任务异常终止".to_string())),
            };
            NotificationChannelResult {
                id: config.id.clone(),
                kind: config.kind.clone(),
                success,
                error,
            }
        })
        .collect()
}

/// 测试发送单个渠道（设置页「发送测试」按钮，使用当前卡片上编辑中的配置）
#[tauri::command]
pub async fn test_external_notification(
    config: NotificationConfig,
    title: String,
    content: String,
) -> Result<(), String> {
    send_one(&config, &title, &content).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escape_preserves_chinese_and_quotes() {
        assert_eq!(escape_json_string("标题\"测试\""), "标题\\\"测试\\\"");
    }

    #[test]
    fn escape_backslash_not_doubled_wrongly() {
        assert_eq!(escape_json_string("a\\b"), "a\\\\b");
    }

    #[test]
    fn escape_keeps_cr_and_lf_semantics() {
        // CRLF 应转义为 \r\n 字面量，而不是丢弃 \r
        assert_eq!(escape_json_string("a\r\nb"), "a\\r\\nb");
        assert_eq!(escape_json_string("a\nb"), "a\\nb");
    }

    #[test]
    fn escape_tab_and_control_chars() {
        assert_eq!(escape_json_string("a\tb"), "a\\tb");
        assert_eq!(escape_json_string("a\u{1}b"), "a\\u0001b");
    }

    #[test]
    fn render_body_valid_json_with_special_chars() {
        let body = render_custom_body(
            "{\"title\":\"{title}\",\"content\":\"{content}\"}",
            "含\"引号\"",
            "第一行\r\n第二行\t制表",
            "2026-12-07 15:00:00",
        )
        .expect("应生成合法 JSON");
        let value: serde_json::Value = serde_json::from_str(&body).expect("应可解析");
        assert_eq!(value["title"], "含\"引号\"");
        assert_eq!(value["content"], "第一行\r\n第二行\t制表");
    }

    #[test]
    fn render_body_rejects_placeholder_outside_string() {
        let result = render_custom_body("{\"count\":{title}}", "3", "x", "t");
        assert!(result.is_err());
    }

    #[test]
    fn render_body_rejects_invalid_template() {
        let result = render_custom_body("not json {title}", "x", "y", "t");
        assert!(result.is_err());
    }

    #[test]
    fn headers_parse_ok_and_skip_blank_lines() {
        let parsed =
            parse_custom_headers("Authorization: Bearer xxx\n\nX-Env: prod").expect("应解析成功");
        assert_eq!(parsed.len(), 2);
    }

    #[test]
    fn headers_reject_line_without_colon() {
        assert!(parse_custom_headers("Authorization Bearer xxx").is_err());
    }

    #[test]
    fn headers_reject_duplicate_names_case_insensitive() {
        assert!(parse_custom_headers("X-Token: a\nx-token: b").is_err());
    }

    #[test]
    fn qq_secret_decrypt_roundtrip() {
        use aes_gcm::aead::{Aead, KeyInit};
        use aes_gcm::{Aes256Gcm, Key, Nonce};
        use base64::{engine::general_purpose::STANDARD, Engine};

        let key = [3u8; 32];
        let nonce = Nonce::from_slice(&[7u8; 12]);
        let cipher = Aes256Gcm::new(Key::<Aes256Gcm>::from_slice(&key));
        let combined = cipher
            .encrypt(nonce, b"test-client-secret".as_ref())
            .expect("加密应成功");
        let mut raw = nonce.to_vec();
        raw.extend_from_slice(&combined);
        let encoded = STANDARD.encode(raw);
        assert_eq!(
            decrypt_qq_client_secret(&encoded, &key).expect("解密应成功"),
            "test-client-secret"
        );
        // 密钥错误时必须失败而不是返回乱码
        assert!(decrypt_qq_client_secret(&encoded, &[9u8; 32]).is_err());
    }

    #[test]
    fn chunk_text_short_text_unchanged() {
        assert_eq!(chunk_text("一小段文字", 3800), vec!["一小段文字".to_string()]);
    }

    #[test]
    fn chunk_text_long_text_lossless() {
        let text = "第一行日志\n".repeat(500) + &"尾".repeat(100);
        let chunks = chunk_text(&text, 100);
        assert!(chunks.len() > 1);
        assert!(chunks.iter().all(|c| c.chars().count() <= 100));
        assert_eq!(chunks.concat(), text);
    }

    #[test]
    fn strip_urls_replaces_links_only() {
        assert_eq!(
            strip_urls("看 https://example.com/a?b=1 好 www.foo.com/x 完"),
            "看 [链接已省略] 好 [链接已省略] 完"
        );
        assert_eq!(strip_urls("没有链接的文本"), "没有链接的文本");
    }

    #[test]
    fn strip_urls_unicode_and_case_safe() {
        // 'İ' 的小写形式字节更长：旧实现先 to_lowercase 再沿用原字节索引会切片 panic；
        // 大写 URL 前缀也应被识别。
        assert_eq!(
            strip_urls("İ 钓到 HTTP://EXAMPLE.COM/a 好"),
            "İ 钓到 [链接已省略] 好"
        );
        assert_eq!(strip_urls("İstanbul 没有链接"), "İstanbul 没有链接");
    }

    #[test]
    fn render_body_does_not_re_substitute_inserted_values() {
        // 标题里恰好含有 {time} 字样时不得被二次替换
        let body = render_custom_body(
            "{\"t\":\"{title}\",\"c\":\"{content}\"}",
            "标题 {time} 字面量",
            "正文",
            "2026-12-07 12:00:00",
        )
        .expect("渲染应成功");
        let parsed: serde_json::Value = serde_json::from_str(&body).expect("应为合法 JSON");
        assert_eq!(parsed["t"], "标题 {time} 字面量");
        assert_eq!(parsed["c"], "正文");
    }

    #[test]
    fn render_body_rejects_placeholder_in_key() {
        assert!(render_custom_body("{\"{title}\":\"x\"}", "t", "c", "now").is_err());
    }
}
