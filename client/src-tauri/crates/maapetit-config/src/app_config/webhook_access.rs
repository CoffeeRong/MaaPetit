//! Host-only consent. Neither config JSON nor a restored backup can grant access.
use super::{make_config_filename, AppConfigState, NotificationGuard, Snapshot};
use maapetit_storage::write_atomic;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::PathBuf,
    sync::Arc,
};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WebhookSpec {
    id: String,
    url: String,
    #[serde(default)]
    headers: String,
    body: String,
}

impl WebhookSpec {
    pub fn new(id: String, url: String, headers: String, body: String) -> Self {
        Self {
            id,
            url,
            headers,
            body,
        }
    }

    fn digest(&self) -> String {
        // Length framing keeps boundaries unambiguous even for multiline templates.
        let mut hash = Sha256::new();
        for field in [&self.id, &self.url, &self.headers, &self.body] {
            hash.update((field.len() as u64).to_be_bytes());
            hash.update(field.as_bytes());
        }
        format!("{:x}", hash.finalize())
    }
}

#[derive(Clone, Default)]
pub struct WebhookApprovals(Arc<BTreeMap<String, Arc<()>>>);

pub(super) struct Permit {
    digest: String,
    generation: Arc<()>,
}

impl Permit {
    pub(super) fn current(&self, snapshot: &Snapshot) -> bool {
        snapshot
            .webhooks
            .as_ref()
            .and_then(|grants| grants.0.get(&self.digest))
            .is_some_and(|token| Arc::ptr_eq(token, &self.generation))
    }
}

impl NotificationGuard {
    /// Bind this request to the exact authorized fields. Never trust a wire flag.
    pub fn bind_webhook(&mut self, spec: &WebhookSpec) -> bool {
        self.webhook = None;
        let digest = spec.digest();
        let Some(generation) = self.approvals.0.get(&digest) else {
            return false;
        };
        self.webhook = Some(Permit {
            digest,
            generation: generation.clone(),
        });
        true
    }
}

impl AppConfigState {
    fn approval_path(&self) -> PathBuf {
        self.data
            .join("config")
            .join(make_config_filename(self.loaded_project_name()))
            .with_extension("webhooks.local.json")
    }

    fn persist_approvals(&self, grants: &WebhookApprovals) -> Result<(), String> {
        let records: Vec<_> = grants.0.keys().collect();
        let data = serde_json::to_vec(&records).map_err(|_| "Invalid Webhook permissions")?;
        write_atomic(&self.approval_path(), data)
            .map_err(|_| "Cannot save Webhook permissions".into())
    }

    fn destinations(&self, snapshot: &Snapshot) -> BTreeSet<String> {
        let project = self.loaded_project_name().unwrap_or_default();
        snapshot
            .notification_channels()
            .grants()
            .filter_map(|(grant, raw)| {
                if raw["type"] != "customWebhook" {
                    return None;
                }
                let opened = crate::notification(project, raw).ok()?;
                let spec = WebhookSpec::new(
                    grant.receipt_id(),
                    opened["url"].as_str()?.to_owned(),
                    opened["headers"].as_str().unwrap_or_default().to_owned(),
                    opened["body"].as_str()?.to_owned(),
                );
                Some(spec.digest())
            })
            .collect()
    }

    pub(super) fn load_webhook_access(&self) {
        if let Ok(mut snapshot) = self.config.lock() {
            // Unreadable permissions are not an empty set. Refuse private sends
            // and require a successful reload before edits or a reported revoke.
            snapshot.webhooks = self.read_approvals(&snapshot).ok();
        }
    }

    fn read_approvals(&self, snapshot: &Snapshot) -> Result<WebhookApprovals, String> {
        let data = match std::fs::read(self.approval_path()) {
            Ok(data) => data,
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
                return Ok(WebhookApprovals::default());
            }
            Err(_) => return Err("Cannot read Webhook permissions".into()),
        };
        let records = serde_json::from_slice::<BTreeSet<String>>(&data)
            .map_err(|_| "Invalid Webhook permissions")?;
        let valid = self.destinations(snapshot);
        let grants = WebhookApprovals(Arc::new(
            records
                .intersection(&valid)
                .map(|key| (key.clone(), Arc::new(())))
                .collect(),
        ));
        if records.len() != grants.0.len() && self._writer.is_some() {
            self.persist_approvals(&grants)?;
        }
        Ok(grants)
    }

    fn approvals(&self, snapshot: &mut Snapshot) -> Result<WebhookApprovals, String> {
        if let Some(grants) = &snapshot.webhooks {
            return Ok(grants.clone());
        }
        let grants = self.read_approvals(snapshot)?;
        snapshot.webhooks = Some(grants.clone());
        Ok(grants)
    }

    /// Prune before publishing any changed config. Edit/undo must not restore consent.
    pub(super) fn prune_webhook_access(
        &self,
        current: &mut Snapshot,
        next: &Snapshot,
    ) -> Result<(), String> {
        if current.value["settings"]["externalNotification"]["configs"]
            == next.value["settings"]["externalNotification"]["configs"]
        {
            return Ok(());
        }
        let mut retained = self.approvals(current)?;
        let previous = retained.0.len();
        if previous == 0 {
            return Ok(());
        }
        let valid = self.destinations(next);
        Arc::make_mut(&mut retained.0).retain(|key, _| valid.contains(key));
        if retained.0.len() != previous {
            self.persist_approvals(&retained)?;
            current.webhooks = Some(retained);
        }
        Ok(())
    }

    /// Only the local main window and the local daemon operator can change consent.
    pub fn private_webhook_access(
        &self,
        spec: &WebhookSpec,
        allow: Option<bool>,
    ) -> Result<bool, String> {
        let mut snapshot = self
            .config
            .lock()
            .map_err(|_| "Configuration unavailable")?;
        let key = spec.digest();
        let mut grants = self.approvals(&mut snapshot)?;
        let approved = grants.0.contains_key(&key);
        let Some(enable) = allow else {
            return Ok(approved);
        };
        if self.blocked || !self.destinations(&snapshot).contains(&key) {
            return Err("Webhook does not match a unique saved channel".into());
        }
        if enable == approved {
            return Ok(approved);
        }
        let entries = Arc::make_mut(&mut grants.0);
        if enable {
            entries.insert(key, Arc::new(()));
        } else {
            entries.remove(&key);
        }
        self.persist_approvals(&grants)?;
        snapshot.webhooks = Some(grants);
        Ok(enable)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};

    fn channel() -> Value {
        json!({"id":"hook", "type":"customWebhook", "url":"http://localhost:1234/a",
            "headers":"X-Token: sensitive", "body":"{}"})
    }

    fn save(host: &AppConfigState, channels: Value) {
        host.commit(
            host.snapshot().revision,
            json!({"version":"1.0","instances":[],
            "settings":{"externalNotification":{"configs":channels}}}),
        )
        .unwrap();
    }

    fn spec() -> WebhookSpec {
        WebhookSpec::new(
            "hook".into(),
            "http://localhost:1234/a".into(),
            "X-Token: sensitive".into(),
            "{}".into(),
        )
    }

    #[test]
    fn consent_is_local_persistent_and_revocable_before_submission() {
        let dir = tempfile::tempdir().unwrap();
        let open = || AppConfigState::acquire(dir.path(), dir.path()).unwrap();
        let host = open();
        let spec = spec();
        assert!(host.private_webhook_access(&spec, Some(true)).is_err());
        save(&host, json!([channel()]));
        assert!(host.private_webhook_access(&spec, Some(true)).unwrap());
        let persisted = std::fs::read_to_string(host.approval_path()).unwrap();
        assert!(!persisted.contains("sensitive") && !persisted.contains("localhost"));
        assert!(!host.web_config().to_string().contains(&spec.digest()));
        drop(host);
        let host = open();
        assert!(host.private_webhook_access(&spec, None).unwrap());
        let mut guard = host.notification_guard(|_| true);
        assert!(guard.bind_webhook(&spec));
        assert!(guard.try_start(|| true, || ()).is_some());
        assert!(!host.private_webhook_access(&spec, Some(false)).unwrap());
        assert!(host.private_webhook_access(&spec, Some(true)).unwrap());
        assert!(guard.try_start(|| true, || ()).is_none());
        let mut renamed = channel();
        renamed["name"] = json!("updated");
        save(&host, json!([renamed]));
        assert!(host.private_webhook_access(&spec, None).unwrap());
        save(&host, json!([]));
        save(&host, json!([channel()]));
        drop(host);
        assert!(!open().private_webhook_access(&spec, None).unwrap());
    }

    #[test]
    fn unreadable_permissions_cannot_silently_skip_revocation_or_pruning() {
        let dir = tempfile::tempdir().unwrap();
        let open = || AppConfigState::acquire(dir.path(), dir.path()).unwrap();
        let host = open();
        let spec = spec();
        save(&host, json!([channel()]));
        host.private_webhook_access(&spec, Some(true)).unwrap();
        let path = host.approval_path();
        let saved = std::fs::read(&path).unwrap();
        drop(host);
        std::fs::write(&path, b"truncated").unwrap();
        let host = open();
        assert!(!host.notification_guard(|_| true).bind_webhook(&spec));
        assert!(host.private_webhook_access(&spec, None).is_err());
        assert!(host.private_webhook_access(&spec, Some(false)).is_err());
        assert!(host
            .commit(
                host.snapshot().revision,
                json!({
                    "version":"1.0","instances":[],
                    "settings":{"externalNotification":{"configs":[]}}
                })
            )
            .is_err());
        std::fs::write(&path, saved).unwrap();
        assert!(!host.private_webhook_access(&spec, Some(false)).unwrap());
        drop(host);
        assert!(!open().private_webhook_access(&spec, None).unwrap());
    }

    #[test]
    fn web_edits_cannot_mint_or_resurrect_consent() {
        let dir = tempfile::tempdir().unwrap();
        let host = AppConfigState::open(dir.path(), dir.path());
        let spec = spec();
        save(&host, json!([channel()]));
        for (field, value) in [
            ("url", "http://localhost:1234/b"),
            ("headers", "X-Token: new"),
            ("body", "[]"),
        ] {
            host.private_webhook_access(&spec, Some(true)).unwrap();
            let mut form = host.web_config();
            let draft = &mut form["config"]["settings"]["externalNotification"]["configs"][0];
            draft[field] = json!(value);
            draft["privateAccess"] = json!(true);
            host.apply_web(serde_json::from_value(form).unwrap())
                .unwrap();
            assert!(
                !host.private_webhook_access(&spec, None).unwrap(),
                "{field}"
            );
            assert!(host.private_webhook_access(&spec, Some(true)).is_err());
            save(&host, json!([channel()]));
            assert!(!host.private_webhook_access(&spec, None).unwrap());
        }
        save(&host, json!([channel(), channel()]));
        assert!(host.private_webhook_access(&spec, Some(true)).is_err());
    }
}
