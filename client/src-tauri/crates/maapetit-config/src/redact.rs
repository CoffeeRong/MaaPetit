use serde_json::Value;

/// Drop retired GET channels before touching the keychain, including unreadable v2 URLs.
pub(super) fn remove_legacy_webhooks(config: &mut Value) -> usize {
    let Some(settings) = config.get_mut("settings").and_then(Value::as_object_mut) else {
        return 0;
    };
    let mut removed = usize::from(settings.remove("runResultWebhook").is_some());
    let Some(notification) = settings.get_mut("externalNotification") else {
        return removed;
    };
    if let Some(channels) = notification
        .get_mut("configs")
        .and_then(Value::as_array_mut)
    {
        let before = channels.len();
        channels.retain(|channel| channel["type"] != "legacyWebhook");
        removed += before - channels.len();
        if removed > 0 && channels.is_empty() {
            if let Some(delivery) = notification
                .get_mut("delivery")
                .and_then(Value::as_object_mut)
            {
                delivery.insert("enable".into(), Value::Bool(false));
            }
        }
    }
    removed
}

/// 从配置中删除旧版凭据字段（备份/导出脱敏使用）。
///
/// 返回删除的字段数量。保留 `credentialStorage` / `credentialVersion` 等非敏感元数据，
/// 但 `*Last4`、`*Configured` 也一并删除，避免备份泄露凭据是否存在及其尾号。
/// 对 `settings.externalNotification.configs` 采用白名单字段投影：
/// - 已知渠道仅保留非敏感结构字段与 `enc:v2:` 本地密文信封，移除标识符（`userOpenid`/`appId`/`group`/`name`）
///   与一切未知附加字段；
/// - 未知/未来渠道仅保留 `id`/`type` 并强制 `enabled = false`，避免未来凭据明文进入备份。
pub(super) fn strip_credential_fields(value: &mut Value) -> usize {
    remove_legacy_webhooks(value)
        + scrub_notification_configs(value)
        + scrub_fields(value, "")
}

/// Allowed non-secret structural fields for known persisted channels in backups.
fn allowed_backup_public_fields(kind: &str) -> Option<&'static [&'static str]> {
    Some(match kind {
        "customWebhook" => &["id", "type", "enabled"],
        "qqBot" => &["id", "type", "enabled", "format"],
        "serverChanMax" => &["id", "type", "enabled"],
        "telegram" => &["id", "type", "enabled"],
        "bark" => &["id", "type", "enabled", "level"],
        _ => return None,
    })
}

fn scrub_channel_object(map: &mut serde_json::Map<String, Value>) -> usize {
    let kind = map
        .get("type")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let Some(public_fields) = allowed_backup_public_fields(&kind) else {
        // Unknown or future channel type: whitelist only id/type and disable so
        // arbitrary plaintext credentials (e.g. token/apiKey) can never leak into backups.
        let mut removed = 0;
        map.retain(|key, val| {
            let keep = matches!(key.as_str(), "id" | "type") && val.is_string();
            if !keep {
                removed += 1;
            }
            keep
        });
        if removed > 0 {
            map.insert("enabled".into(), Value::Bool(false));
        }
        return removed;
    };

    let editable_secrets = crate::channel_fields::stored(&Value::Object(map.clone()))
        .map(|f| f.editable)
        .unwrap_or(&[]);
    let had_topic = kind == "telegram" && map.contains_key("messageThreadId");
    let had_qq_recipient = kind == "qqBot" && (map.contains_key("userOpenid") || map.contains_key("appId"));
    let mut removed = 0;

    map.retain(|key, child| {
        if public_fields.contains(&key.as_str()) {
            return true;
        }
        let is_known_secret = crate::channel_fields::SECRET_FIELDS.contains(&key.as_str())
            && editable_secrets.contains(&key.as_str());
        if is_known_secret {
            let text = child.as_str().unwrap_or_default();
            let empty_string = child.as_str().is_some_and(str::is_empty);
            if empty_string || text.starts_with("enc:v2:") {
                return true;
            }
        }
        removed += 1;
        false
    });

    // Losing a topic or QQ recipient must not broaden or leave an incomplete channel enabled on restore.
    if (had_topic && !map.contains_key("messageThreadId")) || had_qq_recipient {
        map.insert("enabled".into(), Value::Bool(false));
    }
    removed
}

fn scrub_notification_configs(value: &mut Value) -> usize {
    let Some(configs) = value
        .pointer_mut("/settings/externalNotification/configs")
        .and_then(Value::as_array_mut)
    else {
        return 0;
    };
    let mut removed = 0;
    for item in configs {
        if let Some(map) = item.as_object_mut() {
            removed += scrub_channel_object(map);
        }
    }
    removed
}

// Keep authenticated envelopes for local rollback. Legacy XOR and plaintext never go into backups.
fn scrub_fields(value: &mut Value, parent: &str) -> usize {
    match value {
        Value::Object(map) => {
            let mut removed = 0;
            let had_topic = map.get("type").and_then(Value::as_str) == Some("telegram")
                && map.contains_key("messageThreadId");
            map.retain(|key, child| {
                let text = child.as_str().unwrap_or_default();
                let empty_string = child.as_str().is_some_and(str::is_empty);
                let sensitive = parent == "encryptedValues"
                    || key == "args"
                    || crate::channel_fields::SECRET_FIELDS.contains(&key.as_str())
                        && (key != "url" || parent != "proxy" || text.contains('@'));
                if key == "runResultWebhook"
                    || is_credential_key(key)
                    || sensitive && !empty_string && !text.starts_with("enc:v2:")
                {
                    removed += 1;
                    return false;
                }
                removed += scrub_fields(child, key);
                true
            });
            // Losing a topic must not broaden the audience after a restore.
            if had_topic && !map.contains_key("messageThreadId") {
                map.insert("enabled".into(), Value::Bool(false));
            }
            removed
        }
        Value::Array(items) => items.iter_mut().map(|v| scrub_fields(v, parent)).sum(),
        _ => 0,
    }
}

fn is_credential_key(key: &str) -> bool {
    let normalized: String = key
        .chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .map(|c| c.to_ascii_lowercase())
        .collect();
    matches!(
        normalized.as_str(),
        "cdk"
            | "cdkencrypted"
            | "cdklast4"
            | "cdkconfigured"
            | "githubpat"
            | "githubpatencrypted"
            | "githubpatlast4"
            | "githubpatconfigured"
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn backup_redaction_whitelists_known_channels_and_strips_future_secrets_and_identifiers() {
        let mut config = json!({
            "settings": {
                "externalNotification": {
                    "delivery": {"enable": true},
                    "configs": [
                        {
                            "id": "qq-1",
                            "type": "qqBot",
                            "enabled": true,
                            "name": "My Private QQ",
                            "format": "markdown",
                            "appId": "102938475",
                            "appSecret": "enc:v2:sealed-secret",
                            "userOpenid": "openid-sensitive-xyz",
                            "extraToken": "plain-extra"
                        },
                        {
                            "id": "future-1",
                            "type": "futureChannel",
                            "enabled": true,
                            "token": "plain-future-token",
                            "apiKey": "plain-api-key",
                            "endpoint": "https://secret.invalid"
                        },
                        {
                            "id": "hook-1",
                            "type": "customWebhook",
                            "enabled": true,
                            "name": "Internal Hook",
                            "url": "enc:v2:sealed-url",
                            "headers": "Authorization: Bearer leak",
                            "body": "enc:v2:sealed-body",
                            "unknownField": "should-not-remain"
                        }
                    ]
                }
            }
        });

        let removed = strip_credential_fields(&mut config);
        assert!(removed > 0);
        let serialized = config.to_string();
        for forbidden in [
            "openid-sensitive-xyz",
            "102938475",
            "My Private QQ",
            "plain-extra",
            "plain-future-token",
            "plain-api-key",
            "https://secret.invalid",
            "Internal Hook",
            "Bearer leak",
            "should-not-remain",
        ] {
            assert!(!serialized.contains(forbidden), "leaked {forbidden} in {serialized}");
        }
        let channels = config["settings"]["externalNotification"]["configs"]
            .as_array()
            .unwrap();
        // Known qqBot keeps format and enc:v2 envelope, disabled because recipient was stripped.
        assert_eq!(
            channels[0],
            json!({"id": "qq-1", "type": "qqBot", "enabled": false, "format": "markdown", "appSecret": "enc:v2:sealed-secret"})
        );
        // Future channel keeps only id/type and is disabled.
        assert_eq!(
            channels[1],
            json!({"id": "future-1", "type": "futureChannel", "enabled": false})
        );
        // Known webhook keeps enc:v2 url/body, drops plaintext headers, name, and unknown field.
        assert_eq!(
            channels[2],
            json!({"id": "hook-1", "type": "customWebhook", "enabled": true, "url": "enc:v2:sealed-url", "body": "enc:v2:sealed-body"})
        );
    }
}
