//! QQ Bot API helpers for the inbound command gateway.
//!
//! Message evidence and endpoint construction are shared with automatic sends.
//! Retry and fallback decisions belong to the inbound command gateway.

use super::qq_protocol::{messages_url, MessageResponse, ReceiptDecision, API_BASE};
use super::submission::{read_bounded_timeout, BoundedReadError};
use super::QQ_USER_AGENT;
use std::sync::LazyLock;
use std::time::Duration;

const MAX_QQ_GATEWAY_BODY_BYTES: usize = 16 * 1024;
const MAX_QQ_REPLY_BODY_BYTES: usize = 64 * 1024;
const QQ_COMMAND_TIMEOUT: Duration = Duration::from_secs(15);

static QQ_COMMAND_CLIENT: LazyLock<Result<reqwest::Client, String>> = LazyLock::new(|| {
    let builder = reqwest::Client::builder()
        .timeout(QQ_COMMAND_TIMEOUT)
        .retry(reqwest::retry::never())
        .redirect(reqwest::redirect::Policy::none())
        .user_agent(QQ_USER_AGENT);
    #[cfg(test)]
    let builder = builder.no_proxy();
    builder
        .build()
        .map_err(|_| "创建 QQ 请求客户端失败".to_string())
});

fn client() -> Result<reqwest::Client, String> {
    QQ_COMMAND_CLIENT.clone()
}

/// Validate a QQ WebSocket gateway URL before attaching bot credentials.
///
/// Only `wss://` URLs targeting official Tencent QQ Bot gateway domains
/// (`api.sgroup.qq.com`, `sandbox.api.sgroup.qq.com`, or subdomains of
/// `sgroup.qq.com`) without embedded userinfo or control characters are allowed.
pub fn validate_qq_gateway_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.bytes().any(|b| b.is_ascii_control()) {
        return Err("无效的 QQ 网关地址".to_string());
    }
    let parsed = reqwest::Url::parse(trimmed).map_err(|_| "无效的 QQ 网关地址".to_string())?;
    if parsed.scheme() != "wss" || !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("QQ 网关地址必须使用受信任的 wss 协议".to_string());
    }
    let host = parsed
        .host_str()
        .ok_or_else(|| "QQ 网关地址缺少主机名".to_string())?
        .to_ascii_lowercase();
    if host.ends_with('.') || host.parse::<std::net::IpAddr>().is_ok() {
        return Err("QQ 网关地址不在官方白名单内".to_string());
    }
    let allowed = host == "api.sgroup.qq.com"
        || host == "sandbox.api.sgroup.qq.com"
        || host.ends_with(".sgroup.qq.com");
    if !allowed {
        return Err("QQ 网关地址不在官方白名单内".to_string());
    }
    Ok(parsed.into())
}

/// Whether the caller can retry with a simpler message format after a failure.
///
/// Only a confirmed rejection means the request was not accepted. Timeouts,
/// transport errors and malformed receipts stay `Unknown` so a caller never
/// sends a duplicate fallback message after an ambiguous request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum QqSendFailure {
    Auth { http: u16, code: Option<i64> },
    Rejected { http: u16, code: Option<i64> },
    Unknown { http: Option<u16>, reason: &'static str },
}

impl QqSendFailure {
    pub fn is_auth(&self) -> bool {
        matches!(self, Self::Auth { .. })
    }

    pub fn allows_fallback(&self) -> bool {
        matches!(self, Self::Rejected { .. })
    }

    pub fn safe_message(&self) -> String {
        match self {
            Self::Auth { http, code } => format!(
                "QQ 令牌无效或已过期（HTTP {http}{}）",
                code.map(|code| format!("，错误码 {code}")).unwrap_or_default()
            ),
            Self::Rejected { http, code } => format!(
                "QQ 拒绝发送（HTTP {http}{}）",
                code.map(|code| format!("，错误码 {code}")).unwrap_or_default()
            ),
            Self::Unknown { reason, .. } => format!("QQ 发送结果未确认：{reason}"),
        }
    }
}

/// Shared access-token cache lookup (may return a still-valid cached token).
pub async fn qq_access_token(app_id: &str, app_secret: &str) -> Result<std::sync::Arc<str>, String> {
    crate::qq_bot_access_token(app_id, app_secret).await
}

/// Drop the cached token after an authentication failure.
pub fn qq_invalidate_token(token: &std::sync::Arc<str>) {
    crate::qq_bot_invalidate_token(token);
}

pub enum PairingFailure {
    Rejected,
    Network,
}

/// Verify new credentials without reading or populating the delivery cache.
pub async fn pairing_token(app_id: &str, app_secret: &str) -> Result<std::sync::Arc<str>, PairingFailure> {
    super::qq::qq_access_token(
        &client().map_err(|_| PairingFailure::Network)?,
        super::qq::QQ_SERVICE.token_url,
        app_id,
        app_secret,
        true,
    )
    .await
    .map_err(|error| {
        if error.rejected { PairingFailure::Rejected } else { PairingFailure::Network }
    })
}

/// Resolve and validate the WebSocket gateway URL for the bot.
pub async fn qq_gateway_url(token: &std::sync::Arc<str>) -> Result<String, String> {
    qq_gateway_url_from(API_BASE, token).await
}

async fn qq_gateway_url_from(base: &str, token: &std::sync::Arc<str>) -> Result<String, String> {
    let response = client()?
        .get(format!("{base}/gateway"))
        .header("Authorization", format!("QQBot {token}"))
        .send()
        .await
        .map_err(|_| "获取 QQ 网关地址失败：网络请求失败".to_string())?;
    let status = response.status();
    if matches!(
        status,
        reqwest::StatusCode::UNAUTHORIZED | reqwest::StatusCode::FORBIDDEN
    ) {
        crate::qq_bot_invalidate_token(token);
    }
    if !status.is_success() {
        return Err(format!("获取 QQ 网关地址失败（HTTP {}）", status.as_u16()));
    }
    let body = read_bounded_timeout(response, MAX_QQ_GATEWAY_BODY_BYTES, QQ_COMMAND_TIMEOUT)
        .await
        .map_err(|_| "读取 QQ 网关响应失败".to_string())?;
    let value: serde_json::Value =
        serde_json::from_slice(&body).map_err(|_| "解析 QQ 网关响应失败".to_string())?;
    let raw = value
        .get("url")
        .and_then(|v| v.as_str())
        .filter(|u| !u.is_empty())
        .ok_or_else(|| format!("获取 QQ 网关地址失败（HTTP {}）", status.as_u16()))?;
    validate_qq_gateway_url(raw)
}

/// Send one C2C reply segment.
///
/// `content` / `markdown` must already fit one QQ message; callers use the
/// shared `qq_bot_text_chunks` / `qq_bot_markdown_chunks` helpers.
/// Returns `Ok(())` only for a 2xx response with a receipt that confirms
/// acceptance, using the same evidence as automatic notifications.
pub struct QqReplyRequest<'a> {
    pub token: &'a std::sync::Arc<str>,
    pub app_id: &'a str,
    pub openid: &'a str,
    pub msg_id: Option<&'a str>,
    pub seq: u64,
    pub content: &'a str,
    pub markdown: Option<&'a str>,
    pub keyboard_rows: Option<serde_json::Value>,
}

pub async fn qq_send_reply(request: QqReplyRequest<'_>) -> Result<(), QqSendFailure> {
    send_reply_to(request, API_BASE).await
}

pub(super) async fn send_reply_to(
    request: QqReplyRequest<'_>,
    base: &str,
) -> Result<(), QqSendFailure> {
    let QqReplyRequest {
        token,
        app_id,
        openid,
        msg_id,
        seq,
        content,
        markdown,
        keyboard_rows,
    } = request;
    let mut payload = serde_json::json!({
        "msg_seq": seq,
        "msg_type": if markdown.is_some() { 2 } else { 0 },
    });
    if let Some(id) = msg_id.filter(|id| !id.is_empty()) {
        payload["msg_id"] = serde_json::Value::String(id.to_string());
    }
    if let Some(md) = markdown {
        payload["markdown"] = serde_json::json!({ "content": md });
        if let Some(rows) = keyboard_rows {
            payload["keyboard"] = serde_json::json!({ "content": { "rows": rows } });
        }
    } else {
        payload["content"] = serde_json::Value::String(content.to_string());
    }

    let request = client()
        .map_err(|_| QqSendFailure::Unknown {
            http: None,
            reason: "客户端初始化失败",
        })?
        .post(messages_url(base, openid))
        .header("Authorization", format!("QQBot {token}"))
        .header("X-Union-Appid", app_id)
        .json(&payload);

    let response = request.send().await.map_err(|error| QqSendFailure::Unknown {
        http: None,
        reason: if error.is_timeout() {
            "请求超时"
        } else {
            "网络请求失败"
        },
    })?;
    let status = response.status();
    let http = status.as_u16();
    let body = read_bounded_timeout(response, MAX_QQ_REPLY_BODY_BYTES, QQ_COMMAND_TIMEOUT)
        .await
        .map_err(|err| QqSendFailure::Unknown {
            http: Some(http),
            reason: match err {
                BoundedReadError::Timeout => "读取响应超时",
                BoundedReadError::LimitExceeded => "响应体超出上限",
                BoundedReadError::Io(_) => "读取响应失败",
            },
        })?;
    classify_reply_response(token, status, &body)
}

/// Shared wire-receipt classification for QQ C2C command replies.
pub(super) fn classify_reply_response(
    token: &std::sync::Arc<str>,
    status: reqwest::StatusCode,
    body: &[u8],
) -> Result<(), QqSendFailure> {
    let http = status.as_u16();
    let evidence = MessageResponse::parse(status, body);
    if evidence.token_hint {
        crate::qq_bot_invalidate_token(token);
    }
    match evidence.decision {
        ReceiptDecision::Accepted => Ok(()),
        ReceiptDecision::Auth(code) => {
            crate::qq_bot_invalidate_token(token);
            log::warn!("QQ command reply auth failed http={http} qq_code={code:?}");
            Err(QqSendFailure::Auth { http, code })
        }
        ReceiptDecision::Rejected(code) => {
            log::warn!("QQ command reply rejected http={http} qq_code={code:?}");
            Err(QqSendFailure::Rejected { http, code })
        }
        ReceiptDecision::Unknown(reason) => {
            log::warn!("QQ command reply unconfirmed http={http} qq_code=None reason={reason}");
            Err(QqSendFailure::Unknown {
                http: Some(http),
                reason,
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_chunk_helpers_do_not_drop_text() {
        let text = "a".repeat(9000);
        let chunks = crate::qq_bot_text_chunks(&text);
        assert!(chunks.len() > 1);
        assert!(chunks.iter().all(|chunk| chunk.chars().count() <= 3800));
        let markdown = "line\n".repeat(900);
        let chunks = crate::qq_bot_markdown_chunks(&markdown).unwrap();
        assert!(chunks.len() > 1);
        assert!(chunks.iter().all(|chunk| !chunk.is_empty()));
    }

    #[test]
    fn gateway_url_allowlist_blocks_non_official_and_non_wss_targets() {
        for ok in [
            "wss://api.sgroup.qq.com/websocket",
            "wss://sandbox.api.sgroup.qq.com/websocket",
            "wss://gw1.sgroup.qq.com/websocket",
        ] {
            assert!(validate_qq_gateway_url(ok).is_ok(), "{ok}");
        }
        for blocked in [
            "",
            "ws://api.sgroup.qq.com/websocket",
            "ws://127.0.0.1:8080/ws",
            "wss://127.0.0.1/websocket",
            "wss://evil.example.com/websocket",
            "wss://api.sgroup.qq.com.evil.com/websocket",
            "wss://user:pass@api.sgroup.qq.com/websocket",
            "wss://api.sgroup.qq.com./websocket",
            "https://api.sgroup.qq.com/websocket",
        ] {
            assert!(validate_qq_gateway_url(blocked).is_err(), "{blocked}");
        }
    }

    #[tokio::test]
    async fn gateway_and_reply_reject_oversized_responses() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let server = tokio::spawn(async move {
            let (mut stream, _) = listener.accept().await.unwrap();
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf).await;
            let oversized = "x".repeat(MAX_QQ_GATEWAY_BODY_BYTES + 1024);
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                oversized.len(),
                oversized
            );
            let _ = stream.write_all(resp.as_bytes()).await;
        });
        let token: std::sync::Arc<str> = "tok".into();
        let err = qq_gateway_url_from(&format!("http://{addr}"), &token)
            .await
            .unwrap_err();
        assert!(err.contains("读取 QQ 网关响应失败"), "{err}");
        server.await.unwrap();
    }
}
