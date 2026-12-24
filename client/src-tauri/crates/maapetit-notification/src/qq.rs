use super::submission::{
    before_deadline, read_bounded, request_deadline, send_request, shared_fixed_client,
    BoundedReadError, Deadline, Failure, Progress,
};
use super::{
    report_reqwest_error, DeliveryCode, NotificationOperation, RequestStage,
    MAX_SEGMENTS_PER_CHANNEL, QQ_USER_AGENT,
};
use super::qq_protocol::{messages_url, MessageResponse, ReceiptDecision, API_BASE};
use std::{
    collections::HashMap,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, LazyLock, Mutex,
    },
    time::{Duration, Instant},
};

pub(super) struct Qq {
    pub app_id: String,
    pub app_secret: String,
    pub user_openid: String,
    pub markdown: Option<String>,
}

const QQ_TOKEN_URL: &str = "https://bots.qq.com/app/getAppAccessToken";
const MAX_CACHED_TOKENS: usize = 16;
const MAX_QQ_TOKEN_BODY_BYTES: usize = 16 * 1024;
const MAX_QQ_REPLY_BODY_BYTES: usize = 64 * 1024;
pub(super) const QQ_TEXT_CHUNK_LIMIT: usize = 3800;
static QQ_MSG_SEQ: AtomicU64 = AtomicU64::new(0);

struct CachedToken {
    token: Arc<str>,
    expires_at: Instant,
}

static QQ_TOKEN_CACHE: LazyLock<Mutex<HashMap<[u8; 32], CachedToken>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));

type TokenInflightMap = HashMap<[u8; 32], Arc<tokio::sync::Mutex<()>>>;

static QQ_TOKEN_INFLIGHT: LazyLock<Mutex<TokenInflightMap>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));

fn token_cache_key(token_url: &str, app_id: &str, app_secret: &str) -> [u8; 32] {
    use sha2::{Digest, Sha256};
    let mut hash = Sha256::new();
    for part in [token_url, app_id, app_secret] {
        hash.update(part.len().to_be_bytes());
        hash.update(part.as_bytes());
    }
    hash.finalize().into()
}

#[cfg(test)]
pub(super) fn has_cached_token_for(token_url: &str, app_id: &str, app_secret: &str) -> bool {
    let key = token_cache_key(token_url, app_id, app_secret);
    QQ_TOKEN_CACHE.lock().unwrap().contains_key(&key)
}

fn next_qq_msg_seq() -> u64 {
    (QQ_MSG_SEQ.fetch_add(1, Ordering::SeqCst) % 0xFFFF_FFFF) + 1
}

#[derive(Debug)]
pub(super) struct TokenError {
    pub(super) rejected: bool,
    pub(super) message: String,
}

fn lookup_cached_token(key: &[u8; 32]) -> Option<Arc<str>> {
    let mut cache = QQ_TOKEN_CACHE.lock().ok()?;
    let now = Instant::now();
    cache.retain(|_, entry| entry.expires_at > now);
    cache
        .get(key)
        .filter(|entry| entry.expires_at > now + Duration::from_secs(60))
        .map(|entry| Arc::clone(&entry.token))
}

fn store_cached_token(key: [u8; 32], token: Arc<str>, expires_in: u64) {
    if let Ok(mut cache) = QQ_TOKEN_CACHE.lock() {
        let now = Instant::now();
        cache.retain(|_, entry| entry.expires_at > now);
        if cache.len() >= MAX_CACHED_TOKENS && !cache.contains_key(&key) {
            if let Some(oldest_key) = cache
                .iter()
                .min_by_key(|(_, entry)| entry.expires_at)
                .map(|(k, _)| *k)
            {
                cache.remove(&oldest_key);
            }
        }
        cache.insert(
            key,
            CachedToken {
                token,
                expires_at: now
                    .checked_add(Duration::from_secs(expires_in))
                    .unwrap_or(now),
            },
        );
    }
}

fn token_slot_lock(key: [u8; 32]) -> Arc<tokio::sync::Mutex<()>> {
    let mut inflight = QQ_TOKEN_INFLIGHT
        .lock()
        .unwrap_or_else(|err| err.into_inner());
    if inflight.len() >= MAX_CACHED_TOKENS * 2 && !inflight.contains_key(&key) {
        inflight.retain(|_, mutex| Arc::strong_count(mutex) > 1);
    }
    Arc::clone(
        inflight
            .entry(key)
            .or_insert_with(|| Arc::new(tokio::sync::Mutex::new(()))),
    )
}

/// 换取并缓存 access_token（按 `(token_url, app_id, app_secret)` 多槽缓存 + 单飞互斥，提前 60 秒失效）。
pub(super) async fn qq_access_token(
    client: &reqwest::Client,
    token_url: &str,
    app_id: &str,
    app_secret: &str,
    manual: bool,
) -> Result<Arc<str>, TokenError> {
    let key = token_cache_key(token_url, app_id, app_secret);
    if !manual {
        if let Some(token) = lookup_cached_token(&key) {
            return Ok(token);
        }
    }
    // Singleflight per credential tuple so concurrent automatic deliveries and
    // Bot replies for the same QQ app coalesce into a single token exchange,
    // while distinct QQ apps never evict or block each other.
    let _singleflight = if !manual {
        let lock = token_slot_lock(key);
        let guard = lock.lock_owned().await;
        if let Some(token) = lookup_cached_token(&key) {
            return Ok(token);
        }
        Some(guard)
    } else {
        None
    };

    let response = client
        .post(token_url)
        .header("User-Agent", QQ_USER_AGENT)
        .json(&serde_json::json!({ "appId": app_id, "clientSecret": app_secret }))
        .send()
        .await
        .and_then(reqwest::Response::error_for_status)
        .map_err(|error| TokenError {
            rejected: matches!(error.status().map(|s| s.as_u16()), Some(400 | 401 | 403)),
            message: report_reqwest_error(
                NotificationOperation::QqToken,
                RequestStage::RequestSend,
                &error,
                error.status().map(|status| status.as_u16()),
            ),
        })?;
    let status = response.status().as_u16();
    let body = read_bounded(
        response,
        MAX_QQ_TOKEN_BODY_BYTES,
        Deadline::now() + Duration::from_secs(15),
    )
    .await
    .map_err(|error| TokenError {
        rejected: false,
        message: match error {
            BoundedReadError::Io(err) => report_reqwest_error(
                NotificationOperation::QqToken,
                RequestStage::ResponseRead,
                &err,
                Some(status),
            ),
            BoundedReadError::Timeout | BoundedReadError::LimitExceeded => {
                "读取 QQ 令牌响应失败或响应过大".into()
            }
        },
    })?;
    let value: serde_json::Value = serde_json::from_slice(&body).map_err(|_| TokenError {
        rejected: false,
        message: "解析 QQ 令牌响应失败".into(),
    })?;
    if let Some(token) = value
        .get("access_token")
        .and_then(|v| v.as_str())
        .filter(|t| !t.is_empty())
    {
        let expires_in = value
            .get("expires_in")
            .and_then(|v| v.as_u64().or_else(|| v.as_str()?.parse().ok()))
            .unwrap_or(7200);
        let token: Arc<str> = token.into();
        if !manual {
            store_cached_token(key, Arc::clone(&token), expires_in);
        }
        return Ok(token);
    }
    Err(TokenError {
        rejected: value.get("code").is_some(),
        message: "QQ 官方机器人获取 access_token 失败".into(),
    })
}

pub(super) fn chunk_text(text: &str, limit: usize) -> Vec<String> {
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

#[derive(Clone, Copy)]
pub(super) struct QqService<'a> {
    pub(super) token_url: &'a str,
    pub(super) api_url: &'a str,
}

pub(super) const QQ_SERVICE: QqService<'static> = QqService {
    token_url: QQ_TOKEN_URL,
    api_url: API_BASE,
};

/// Evict only the rejected issuance, even if QQ reuses the same token bytes.
pub fn qq_bot_invalidate_token(token: &Arc<str>) {
    if let Ok(mut cache) = QQ_TOKEN_CACHE.lock() {
        cache.retain(|_, entry| !Arc::ptr_eq(&entry.token, token));
    }
}

/// Shared QQ Bot access token lookup for notification delivery and the command gateway.
/// Uses the same multi-slot singleflight cache and expiry handling as automatic notifications.
pub async fn qq_bot_access_token(app_id: &str, app_secret: &str) -> Result<Arc<str>, String> {
    let client = shared_fixed_client(NotificationOperation::QqToken)
        .map_err(|(_, msg)| msg)?;
    qq_access_token(&client, QQ_TOKEN_URL, app_id, app_secret, false)
        .await
        .map_err(|error| error.message)
}

/// Split a QQ text reply with the same limits used by automatic notifications.
pub fn qq_bot_text_chunks(content: &str) -> Vec<String> {
    let chunks = chunk_text(content, QQ_TEXT_CHUNK_LIMIT - 16);
    let total = chunks.len();
    chunks
        .into_iter()
        .enumerate()
        .map(|(index, chunk)| {
            if total > 1 {
                format!("[{}/{}]\n{chunk}", index + 1, total)
            } else {
                chunk
            }
        })
        .collect()
}

/// Split a QQ Markdown reply with the same limits used by automatic notifications.
pub fn qq_bot_markdown_chunks(content: &str) -> Result<Vec<String>, String> {
    markdown_chunks(content).map_err(|_| "QQ Markdown 内容为空或单行过长".to_string())
}

// Local UTF-16 budget, independent of the plain text limit. Keep complete
// lines together so inline formatting and escape sequences never span requests.
pub(super) const QQ_MARKDOWN_LIMIT: usize = 1800;

pub(super) fn markdown_chunks(body: &str) -> Result<Vec<String>, Failure> {
    let mut chunks = split_markdown_lines(body, QQ_MARKDOWN_LIMIT)?;
    if chunks.len() == 1 {
        return Ok(chunks);
    }

    // Reserve the longest prefix before sending anything. Repacking can
    // increase the total across a digit boundary (e.g. 9 -> 10).
    let prefix = |index, total| format!("（{index}/{total}）  \n");
    loop {
        let total = chunks.len();
        let reserved = prefix(total, total).encode_utf16().count();
        chunks = split_markdown_lines(body, QQ_MARKDOWN_LIMIT - reserved)?;
        let total = chunks.len();
        if prefix(total, total).encode_utf16().count() <= reserved {
            for (index, chunk) in chunks.iter_mut().enumerate() {
                chunk.insert_str(0, &prefix(index + 1, total));
            }
            return Ok(chunks);
        }
    }
}

pub(super) fn split_markdown_lines(body: &str, budget: usize) -> Result<Vec<String>, Failure> {
    let mut chunks = Vec::new();
    let mut chunk = String::new();
    let mut used = 0;
    let mut paragraph = false;
    for line in body.lines() {
        if line.is_empty() {
            paragraph = true;
            continue;
        }
        let size = line.encode_utf16().count();
        if size > budget {
            return Err((DeliveryCode::InvalidConfig, "QQ Markdown 单行过长".into()));
        }
        // Keep a paragraph break only when both lines fit in this message.
        let separator = if paragraph { "\n\n" } else { "  \n" };
        if !chunk.is_empty() {
            if used + separator.len() + size > budget {
                chunks.push(std::mem::take(&mut chunk));
                used = 0;
            } else {
                chunk.push_str(separator);
                used += separator.len();
            }
        }
        chunk.push_str(line);
        used += size;
        paragraph = false;
    }
    if chunk.is_empty() {
        return Err((DeliveryCode::InvalidConfig, "QQ Markdown 内容为空".into()));
    }
    chunks.push(chunk);
    Ok(chunks)
}

pub(super) fn qq_payload(markdown: bool, text: String) -> serde_json::Value {
    let seq = next_qq_msg_seq();
    if markdown {
        serde_json::json!({"markdown": {"content": text}, "msg_type": 2, "msg_seq": seq})
    } else {
        serde_json::json!({"content": text, "msg_type": 0, "msg_seq": seq})
    }
}

pub(super) async fn send_qq_bot(
    config: &Qq,
    title: &str,
    content: &str,
    deadline: Deadline,
    progress: &Progress,
    manual: bool,
    service: QqService<'_>,
) -> Result<(), Failure> {
    let app_id = config.app_id.trim();
    let secret = config.app_secret.trim();
    let openid = config.user_openid.trim();
    if app_id.is_empty() || secret.is_empty() || openid.is_empty() {
        return Err((
            DeliveryCode::InvalidConfig,
            "QQ 机器人尚未绑定，请先扫码绑定".into(),
        ));
    }
    let client = shared_fixed_client(NotificationOperation::QqSend)?;
    let markdown = config.markdown.is_some();
    let chunks = if markdown {
        markdown_chunks(config.markdown.as_deref().unwrap_or_default())?
    } else {
        chunk_text(&format!("{title}\n{content}"), QQ_TEXT_CHUNK_LIMIT - 16)
    };
    let total = chunks.len();
    if total > MAX_SEGMENTS_PER_CHANNEL {
        return Err((
            DeliveryCode::InvalidConfig,
            "QQ 消息分段数超出上限".into(),
        ));
    }
    let url = messages_url(service.api_url, openid);
    for (offset, chunk) in chunks.into_iter().enumerate() {
        let index = offset + 1;
        progress
            .lock()
            .unwrap()
            .prepare_token(index, total, deadline)?;
        let token = before_deadline(
            request_deadline(deadline),
            qq_access_token(&client, service.token_url, app_id, secret, manual),
        )
        .await?
        .map_err(|_| {
            (
                DeliveryCode::TokenFailed,
                "无法获取 QQ 令牌，请检查绑定和网络".into(),
            )
        })?;
        let text = if !markdown && total > 1 {
            format!("[{index}/{total}]\n{chunk}")
        } else {
            chunk
        };
        let request = client
            .post(&url)
            .header("Authorization", format!("QQBot {token}"))
            .header("X-Union-Appid", app_id)
            .header("User-Agent", QQ_USER_AGENT)
            .json(&qq_payload(markdown, text))
            .build()
            .map_err(|_| (DeliveryCode::InvalidConfig, "QQ 请求配置无效".into()))?;
        progress.lock().unwrap().connecting();
        let request_end = request_deadline(deadline);
        let response = send_request(
            NotificationOperation::QqSend,
            &client,
            request,
            request_end,
            progress,
        )
        .await?;
        let status = response.status();
        if matches!(
            status,
            reqwest::StatusCode::UNAUTHORIZED | reqwest::StatusCode::FORBIDDEN
        ) {
            qq_bot_invalidate_token(&token);
        }
        let body = read_bounded(response, MAX_QQ_REPLY_BODY_BYTES, request_end)
            .await
            .map_err(|error| match error {
                BoundedReadError::Timeout => {
                    (DeliveryCode::Deadline, "通知投递超时".into())
                }
                BoundedReadError::LimitExceeded => {
                    log::warn!(
                        "QQ automatic delivery response exceeded limit http={}",
                        status.as_u16()
                    );
                    (DeliveryCode::ResponseReadFailed, "QQ 响应体超出大小上限".into())
                }
                BoundedReadError::Io(err) => {
                    report_reqwest_error(
                        NotificationOperation::QqSend,
                        RequestStage::ResponseRead,
                        &err,
                        Some(status.as_u16()),
                    );
                    (DeliveryCode::ResponseReadFailed, "无法读取 QQ 响应".into())
                }
            })?;
        let evidence = MessageResponse::parse(status, &body);
        if evidence.token_hint {
            qq_bot_invalidate_token(&token);
        }
        let http = status.as_u16();
        // Automatic delivery never replays a segment. Keep an allowlist of
        // actionable, non-sensitive diagnostic messages and log sanitized codes.
        match evidence.decision {
            ReceiptDecision::Accepted => {}
            ReceiptDecision::Rejected(Some(40054004)) => {
                log::warn!("QQ automatic delivery rejected http={http} qq_code=Some(40054004)");
                return Err((
                    DeliveryCode::QqRejected,
                    "QQ 拒收通知，请先在 QQ 中添加机器人为好友。".into(),
                ));
            }
            ReceiptDecision::Rejected(Some(code)) => {
                log::warn!("QQ automatic delivery rejected http={http} qq_code=Some({code})");
                return Err((
                    DeliveryCode::QqRejected,
                    format!("QQ 拒收通知（错误码 {code}），请检查机器人配置或发送权限。"),
                ));
            }
            ReceiptDecision::Auth(code) => {
                log::warn!("QQ automatic delivery auth failed http={http} qq_code={code:?}");
                return Err((
                    DeliveryCode::QqRejected,
                    "QQ 拒收通知，机器人令牌无效。若再次失败，请检查扫码绑定。".into(),
                ));
            }
            ReceiptDecision::Rejected(None) => {
                log::warn!("QQ automatic delivery rejected without code http={http}");
                return Err((
                    DeliveryCode::QqResponseUnconfirmed,
                    "未能确认 QQ 已受理".into(),
                ));
            }
            ReceiptDecision::Unknown(reason) => {
                log::warn!("QQ automatic delivery unconfirmed http={http} reason={reason}");
                return Err((
                    DeliveryCode::QqResponseUnconfirmed,
                    "未能确认 QQ 已受理".into(),
                ));
            }
        }
        progress.lock().unwrap().accept();
    }
    Ok(())
}
