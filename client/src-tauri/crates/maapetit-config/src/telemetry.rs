//! Shared telemetry consent and release-channel gating rules.
//!
//! All three optional telemetry channels are opt-in and default to disabled.
//! A switch takes effect only when a valid consent record for the current
//! privacy policy version is present alongside an explicit `true` boolean.

/// Current privacy policy version required for telemetry consent.
pub const TELEMETRY_POLICY_VERSION: &str = "1.0";

/// Returns whether `settings.telemetryConsent` records a valid confirmation
/// for [`TELEMETRY_POLICY_VERSION`].
pub fn has_valid_telemetry_consent(settings: &serde_json::Value) -> bool {
    let Some(consent) = settings.get("telemetryConsent").and_then(|v| v.as_object()) else {
        return false;
    };
    if consent.get("policyVersion").and_then(|v| v.as_str()) != Some(TELEMETRY_POLICY_VERSION) {
        return false;
    }
    consent.get("confirmedAt").is_some_and(|v| {
        v.as_u64().is_some_and(|n| n > 0)
            || v.as_f64().is_some_and(|n| n.is_finite() && n > 0.0)
    })
}

/// Returns whether the named telemetry switch in `settings` is explicitly
/// enabled under a valid consent record.
pub fn telemetry_switch_enabled(settings: &serde_json::Value, key: &str) -> bool {
    has_valid_telemetry_consent(settings)
        && settings.get(key).and_then(|v| v.as_bool()) == Some(true)
}

/// Returns whether `version` represents a debug/development or non-public
/// prerelease build where telemetry uploads must be blocked.
///
/// Extends the frontend `isDebugVersion` rule while preserving substring
/// matching for `DEBUG` builds (e.g. `1.0.0+DEBUG`).
pub fn is_telemetry_debug_version(version: &str) -> bool {
    if version.is_empty() {
        return false;
    }
    if version == "DEBUG_VERSION" || version.contains("DEBUG") {
        return true;
    }

    let normalized = version.trim_start_matches(['v', 'V']);
    if let Ok(parsed) = semver::Version::parse(normalized) {
        if parsed.pre.is_empty() {
            return false;
        }
        return !parsed
            .pre
            .as_str()
            .split('.')
            .any(|tag| tag == "beta" || tag == "rc");
    }

    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn consent_requires_matching_version_and_positive_timestamp() {
        assert!(!has_valid_telemetry_consent(&json!({})));
        assert!(!has_valid_telemetry_consent(&serde_json::Value::Null));
        assert!(!has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "0.9", "confirmedAt": 1_766_000_000_000_u64 }
        })));
        assert!(!has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "1.0", "confirmedAt": 0 }
        })));
        assert!(!has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "1.0", "confirmedAt": -5 }
        })));
        assert!(!has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "1.0", "confirmedAt": "1766000000000" }
        })));
        assert!(has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "1.0", "confirmedAt": 1_766_000_000_000_u64 }
        })));
        assert!(has_valid_telemetry_consent(&json!({
            "telemetryConsent": { "policyVersion": "1.0", "confirmedAt": 1766000000000.5 }
        })));
    }

    #[test]
    fn switch_requires_both_valid_consent_and_explicit_true() {
        let valid_consent = json!({ "policyVersion": "1.0", "confirmedAt": 1_766_000_000_000_u64 });
        assert!(!telemetry_switch_enabled(
            &json!({ "helpImproveSoftware": true }),
            "helpImproveSoftware"
        ));
        assert!(!telemetry_switch_enabled(
            &json!({ "telemetryConsent": valid_consent }),
            "helpImproveSoftware"
        ));
        assert!(!telemetry_switch_enabled(
            &json!({ "telemetryConsent": valid_consent, "helpImproveSoftware": false }),
            "helpImproveSoftware"
        ));
        assert!(telemetry_switch_enabled(
            &json!({ "telemetryConsent": valid_consent, "helpImproveSoftware": true }),
            "helpImproveSoftware"
        ));
    }

    #[test]
    fn debug_version_blocks_debug_and_non_beta_rc_prereleases() {
        assert!(!is_telemetry_debug_version(""));
        assert!(!is_telemetry_debug_version("1.0.0"));
        assert!(!is_telemetry_debug_version("v0.3.0-beta.6"));
        assert!(!is_telemetry_debug_version("0.3.0-rc.1"));
        assert!(is_telemetry_debug_version("DEBUG_VERSION"));
        assert!(is_telemetry_debug_version("1.0.0+DEBUG"));
        assert!(is_telemetry_debug_version("0.3.0-ci.42"));
        assert!(is_telemetry_debug_version("0.3.0-alpha.1"));
        assert!(is_telemetry_debug_version("0.3.0-dev.1"));
    }

    #[test]
    fn shared_telemetry_consent_fixture_matches() {
        let raw: serde_json::Value = serde_json::from_str(include_str!(
            "../../../../../tests/fixtures/telemetry_consent.json"
        ))
        .expect("valid shared fixture json");
        assert_eq!(raw["policyVersion"].as_str(), Some(TELEMETRY_POLICY_VERSION));
        let cases = raw["cases"].as_array().expect("cases array");
        assert!(!cases.is_empty());
        for case in cases {
            let name = case["name"].as_str().unwrap();
            let settings = &case["settings"];
            assert_eq!(
                has_valid_telemetry_consent(settings),
                case["expectedConsent"].as_bool().unwrap(),
                "consent mismatch for {name}"
            );
            assert_eq!(
                telemetry_switch_enabled(settings, "helpImproveSoftware"),
                case["expectedSoftware"].as_bool().unwrap(),
                "switch mismatch for {name}"
            );
        }
    }
}
