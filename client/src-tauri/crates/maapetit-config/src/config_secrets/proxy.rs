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
    open_field(project, raw, AAD).map(Some)
}
