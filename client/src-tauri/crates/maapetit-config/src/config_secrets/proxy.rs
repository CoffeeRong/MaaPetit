//! Keep endpoint and credentials in one authenticated value. A host edit
//! cannot attach the old credentials to a separate, unverified destination.
use super::{has_sealed_prefix, open_field, Value};

pub(super) const PATH: &str = "/settings/proxy/url";
pub(super) const AAD: &str = "settings:proxy:url";

pub(super) fn protected_url(config: &Value) -> Option<&str> {
    config
        .pointer(PATH)?
        .as_str()
        .filter(|s| s.contains('@') || has_sealed_prefix(s))
}

pub(crate) fn resolve(project: &str, config: &Value) -> Result<Option<String>, String> {
    let Some(field) = config.pointer(PATH) else {
        return Ok(None);
    };
    let raw = field.as_str().ok_or(super::INVALID)?.trim();
    if raw.is_empty() {
        return Ok(None);
    };
    if raw.contains('@') {
        return Err("代理认证尚未完成迁移，请恢复原账户凭据或重置锁定项".into());
    }
    let opened = open_field(project, raw, AAD)?;
    let trimmed = opened.trim();
    if trimmed.is_empty() {
        Ok(None)
    } else {
        Ok(Some(trimmed.to_owned()))
    }
}

/// The desktop edits the complete URL. Do not silently carry the previous
/// credentials to another destination when only the host, port or scheme changed.
pub(super) fn check_edit(
    project: &str,
    before: &Value,
    after: &Value,
) -> Result<(), crate::CommitError> {
    fn split(raw: &str) -> Option<(&str, &str, &str)> {
        let (scheme, rest) = raw.trim().split_once("://")?;
        let (auth, host) = rest.rsplit_once('@')?;
        Some((scheme, auth, host))
    }
    let Some(next) = protected_url(after).and_then(split) else {
        return Ok(());
    };
    let Some(raw) = protected_url(before) else {
        return Ok(());
    };
    let Ok(old) = open_field(project, raw, AAD) else {
        return Ok(());
    };
    if let Some(prev) = split(&old) {
        if prev != next && prev.1 == next.1 {
            return Err(crate::CommitError::Invalid(
                "更换代理目标前请先清空并保存旧代理，再填写新地址和认证信息",
            ));
        }
    }
    Ok(())
}
