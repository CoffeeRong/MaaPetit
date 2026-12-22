//! Explicit browser projection. Fields added to the disk format remain local.
use super::{
    config_secrets::{inspect_locked, Change::Replace, LockedSecretScope::ExternalNotification},
    CommitReceipt,
};
use crate::{
    AppConfigState, CommitError,
    CommitError::{Conflict, Invalid},
};
use chrono::NaiveTime;
use serde::de::IgnoredAny;
use serde_json::{
    json, Value,
    Value::{Array, Null, Object},
};
use std::{collections::HashSet, io::Result as IoResult};

/// Copy only fields owned by this view.
fn select(source: &Value, fields: &[&str]) -> Value {
    Object(
        fields
            .iter()
            .filter_map(|&key| Some((key.to_owned(), source.get(key)?.clone())))
            .collect(),
    )
}
const DISPLAY: &[&str] = &[
    "language",
    "theme",
    "accentColor",
    "backgroundOpacity",
    "backgroundBlur",
    "showOptionPreview",
];
const SETTINGS: &[&str] = &[
    "screenshotFrameRate",
    "setupVersion",
    "consentRecord",
    "acknowledgedAnnouncements",
    "helpImproveSoftware",
    "helpImproveUsageTelemetry",
    "helpImproveCoastalSamples",
    "onboardingCompleted",
    "welcomeShownHash",
    "confirmBeforeDelete",
    "autoStartInstanceId",
    "autoRunOnLaunch",
    "autoStartRemovedInstanceName",
    "releaseWindowWhenIdle",
    "tcpCompatMode",
    "hotkeys",
    "hdrCaptureMode",
    "hdrBrightness",
    "maxLogsPerInstance",
    "preActionConnectDelaySec",
    "preflightAcks",
    "autoClearLogsOnLaunch",
    "logRetentionDays",
    "logRetentionConfigured",
];
const INSTANCE: &[&str] = &[
    "id",
    "name",
    "controllerName",
    "resourceName",
    "controllerId",
    "resourceId",
    "schedulePolicies",
];
const TASK: &[&str] = &[
    "id",
    "taskName",
    "enabled",
    "enabledByController",
    "expanded",
    "collapsedOptions",
    "customName",
];

mod access;
use access::{merge_options, options};

fn task_view(task: &Value, project: Option<&Value>) -> Value {
    let mut visible = select(task, TASK);
    visible["optionValues"] = options(&task["optionValues"], project);
    visible
}

/// Business configuration, never an unrestricted disk image.
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConfigChange {
    /// A client may echo GET metadata. Only the host can determine lock state.
    #[serde(rename = "lockedSecrets")]
    _locks: Option<IgnoredAny>,
    /// Opaque correlation ID. Never used for authorization.
    pub change: Option<String>,
    revision: u64,
    config: Value,
}

/// Only update fields visible to this client. Missing optional fields mean reset.
fn replace(target: &mut Value, source: &Value, keys: &[&str]) {
    if !target.is_object() {
        *target = json!({});
    }
    for &key in keys {
        if let Some(value) = source.get(key) {
            target[key] = value.clone();
        } else if let Some(object) = target.as_object_mut() {
            object.remove(key);
        }
    }
}

const ROOT: &[&str] = &[
    "presetInitialized",
    "nikkiPresetVersion",
    "interfaceTaskSnapshot",
    "newTaskNames",
];
const DEVICE: &[&str] = &["windowName", "adbDeviceName"];
const UPDATE: &[&str] = &["channel", "autoUpdate", "autoCheckIntervalMinutes"];
const STATUS: &[&str] = &[
    "cdkConfigured",
    "cdkLast4",
    "githubPatConfigured",
    "githubPatLast4",
    "credentialStorage",
    "credentialVersion",
];

fn stable_id(value: &Value) -> Result<&str, CommitError> {
    value["id"]
        .as_str()
        .filter(|s| !s.trim().is_empty() && s.len() <= 256)
        .ok_or(Invalid("无效 ID"))
}

/// Parse stable IDs before looking up host-only state. Never merge by list position.
fn unique(items: &Value) -> Result<&[Value], CommitError> {
    let values = items.as_array().ok_or(Invalid("缺少列表"))?;
    let mut ids = HashSet::new();
    for value in values {
        let id = stable_id(value)?;
        if !ids.insert(id) {
            return Err(Invalid("重复 ID"));
        }
    }
    Ok(values)
}

/// Recover private fields only for the same logical object.
fn previous(list: &Value, value: &Value) -> Value {
    list.as_array()
        .into_iter()
        .flatten()
        .find(|v| v["id"] == value["id"])
        .cloned()
        .unwrap_or_else(|| json!({}))
}

/// Reject out-of-range weekdays and invalid clock times before publication.
fn schedules(value: &Value) -> Result<(), CommitError> {
    if value.is_null() {
        return Ok(());
    }
    for policy in unique(value)? {
        if !policy["name"].is_string()
            || !policy["enabled"].is_boolean()
            || !policy["weekdays"]
                .as_array()
                .is_some_and(|v| v.iter().all(|n| n.as_u64().is_some_and(|d| d < 7)))
            || !policy["times"].as_array().is_some_and(|v| {
                v.iter().all(|t| {
                    t.as_str().is_some_and(|s| {
                        s.len() == 5 && NaiveTime::parse_from_str(s, "%H:%M").is_ok()
                    })
                })
            })
        {
            return Err(Invalid("无效定时策略"));
        }
    }
    Ok(())
}

/// Normalize Bot command authorization keys before projecting or saving,
/// preserving legacy `qqCommands` booleans and stripping non-boolean values.
fn delivery_view(delivery: &Value) -> Value {
    let mut view = select(delivery, crate::channel_fields::DELIVERY_FIELDS);
    if view.get("botCommands").and_then(Value::as_bool).is_none() {
        // A malformed/null new key falls back to the legacy boolean instead of
        // leaving a non-boolean value in the browser projection.
        if let Some(object) = view.as_object_mut() {
            object.remove("botCommands");
        }
        if let Some(legacy) = delivery.get("qqCommands").and_then(Value::as_bool) {
            view["botCommands"] = Value::Bool(legacy);
        }
    }
    if view.get("botControl").and_then(Value::as_bool).is_none() {
        if let Some(object) = view.as_object_mut() {
            object.remove("botControl");
        }
    }
    view
}

/// Resolve each submitted identity exactly once against the checked base
/// revision. Legacy slots are explicit references, not incoming list positions.
fn notification_inputs<'a>(
    saved: &'a Value,
    incoming: &'a Value,
) -> Result<Vec<(&'a Value, &'a Value)>, CommitError> {
    let mut ids = HashSet::new();
    let mut slots = HashSet::new();
    let mut inputs = Vec::new();
    let items = incoming.as_array().ok_or(Invalid("缺少列表"))?;
    for (index, item) in items.iter().enumerate() {
        // A placeholder carries no editable data. Only the checked host
        // revision can supply its contents when the channels are merged.
        if item.is_null() {
            if !saved
                .get(index)
                .is_some_and(crate::future_channels::hidden_slot)
            {
                return Err(Invalid("无效的通知渠道占位"));
            }
            continue;
        }
        let old = if let Some(slot) = item.get("legacyChannelIndex") {
            let index = slot
                .as_u64()
                .and_then(|n| usize::try_from(n).ok())
                .ok_or(Invalid("无效的旧渠道下标"))?;
            let original = saved.get(index).ok_or(Invalid("无效的旧渠道下标"))?;
            if item["id"] != ""
                || !slots.insert(index)
                || !(original.get("id").is_none() || original["id"] == "")
                || original["type"] != item["type"]
            {
                return Err(Invalid("旧通知渠道与原配置不匹配"));
            }
            original
        } else {
            let id = stable_id(item)?;
            let mut matches = saved
                .as_array()
                .into_iter()
                .flatten()
                .filter(|c| c["id"] == id);
            let old = matches.next();
            if !ids.insert(id) || matches.next().is_some() {
                return Err(Invalid("重复 ID"));
            }
            old.unwrap_or(&Null)
        };
        inputs.push((item, old));
    }
    Ok(inputs)
}

/// Channels are replaced as units. Never attach stored headers or body to a new endpoint.
fn notifications(previous_settings: &Value, incoming: &Value) -> Result<Value, CommitError> {
    let mut channels = Vec::new();
    for (item, old) in notification_inputs(&previous_settings["configs"], &incoming["configs"])? {
        let policy = crate::channel_fields::stored(item).ok_or(Invalid("未知通知渠道"))?;
        crate::channel_fields::validate(item).map_err(Invalid)?;
        let fields = policy.editable;
        let secret = policy.primary;
        let mut channel = select(item, &["id", "type"]);
        let supplied = |key: &str| item[key].as_str().is_some_and(|s| !s.trim().is_empty());
        if policy.replace_together && !(supplied(secret) && supplied("chatId")) {
            // An incomplete browser draft may pause an existing destination, never
            // redirect its stored token or erase its topic. Blank fields are a
            // masked round trip and may accompany a switch-only change.
            if fields.iter().any(|&key| supplied(key)) && item["enabled"] != false {
                return Err(Invalid("请完整填写 Telegram 令牌和聊天 ID"));
            }
            if old["type"] == item["type"] {
                channel = old.clone();
            }
        } else if !supplied(secret) && old["type"] == item["type"] {
            channel = old.clone();
            // Redacted fields round-trip as empty strings. Only explicit replacements edit them.
            for &key in fields {
                if item[key].as_str().is_some_and(|s| !s.trim().is_empty()) {
                    channel[key] = item[key].clone();
                }
            }
        } else {
            replace(&mut channel, item, fields);
        }
        if let Some(enabled) = item.get("enabled") {
            if !enabled.is_boolean() {
                return Err(Invalid("无效的通知渠道开关"));
            }
            channel["enabled"] = enabled.clone();
        }
        channels.push(channel);
    }
    let incoming_delivery = &incoming["delivery"];
    for key in ["botCommands", "qqCommands", "botControl"] {
        if let Some(value) = incoming_delivery.get(key) {
            if !value.is_boolean() {
                return Err(Invalid("无效的 Bot 指令开关"));
            }
        }
    }
    let mut delivery = delivery_view(incoming_delivery);
    // Older Web clients may not send Bot authorization keys at all. Preserve
    // stored values and default to disabled (explicit opt-in) when absent.
    let previous = delivery_view(&previous_settings["delivery"]);
    let commands_provided = incoming_delivery.get("botCommands").is_some()
        || incoming_delivery.get("qqCommands").is_some();
    if !commands_provided {
        delivery["botCommands"] = previous
            .get("botCommands")
            .cloned()
            .unwrap_or(Value::Bool(false));
    }
    if incoming_delivery.get("botControl").is_none() {
        delivery["botControl"] = previous
            .get("botControl")
            .cloned()
            .unwrap_or(Value::Bool(false));
    }
    Ok(json!({"delivery": delivery,"configs":channels}))
}

fn canonical_task_name(v: &Value) -> Option<&str> {
    match v.as_str() {
        Some("__MXU_PRETASK__start_game" | "__MXU_PRETASK__start_game_macos") => Some("start_game"),
        other => other,
    }
}

impl AppConfigState {
    /// Project a versioned browser view, excluding credentials even after failed migration.
    pub fn web_config(&self) -> Value {
        let snapshot = self.snapshot();
        let mut status = inspect_locked(
            self.loaded_project_name().unwrap_or_default(),
            &snapshot.value,
        );
        status
            .locked_secrets
            .retain(|entry| !matches!(entry.scope, ExternalNotification { .. }));
        json!({"revision":snapshot.revision,"config":self.project_config(&snapshot.value),"lockedSecrets":status.locked_secrets})
    }

    /// Backups and live data share the same projection, including nested password filtering.
    pub fn export_config(&self, backup: Option<&str>) -> IoResult<Value> {
        let mut view = match backup {
            Some(id) => self.project_config(&self.read_backup(id)?),
            None => self.project_config(&self.snapshot().value),
        };
        if let Some(settings) = view["settings"].as_object_mut() {
            settings.remove("backgroundImage");
            settings.remove("externalNotification");
            settings.remove("mirrorChyan");
            settings.remove("consentRecord");
            settings.remove("acknowledgedAnnouncements");
        }
        for instance in view["instances"].as_array_mut().into_iter().flatten() {
            if let Some(fields) = instance.as_object_mut() {
                fields.remove("preActions");
            }
        }
        Ok(view)
    }

    /// Shared positive selection of transferable settings and project tasks.
    fn project_config(&self, data: &Value) -> Value {
        let mut view = select(data, ROOT);
        view["version"] = data["version"].clone();
        view["settings"] = select(&data["settings"], SETTINGS);
        if let Some(server) = data["settings"].get("gameServer").and_then(Value::as_str) {
            view["settings"]["gameServer"] = json!(server);
        }
        replace(&mut view["settings"], &data["settings"], DISPLAY);
        let notify = &data["settings"]["externalNotification"];
        if let Some(channels) = notify["configs"].as_array() {
            let visible: Vec<_> = channels
                .iter()
                .enumerate()
                .map(|(index, channel)| {
                    if crate::future_channels::hidden_slot(channel) {
                        return Null;
                    }
                    let mut visible = select(channel, &["id", "type", "enabled", "format"]);
                    if channel.get("id").is_none() || channel["id"] == "" {
                        visible["id"] = json!("");
                        visible["legacyChannelIndex"] = json!(index);
                    }
                    visible
                })
                .collect();
            view["settings"]["externalNotification"] =
                json!({"delivery":delivery_view(&notify["delivery"]),"configs":visible});
        }
        let mirror = &data["settings"]["mirrorChyan"];
        if mirror.is_object() {
            let mut public = select(mirror, UPDATE);
            replace(&mut public, mirror, STATUS);
            view["settings"]["mirrorChyan"] = public;
        }
        if data["settings"]["backgroundImage"].is_string() {
            view["settings"]["backgroundImage"] = json!("managed");
        }
        view["globalOptionValues"] = options(&data["globalOptionValues"], self.interface());
        view["instances"] = Array(
            data["instances"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|instance| {
                    let mut visible = select(instance, INSTANCE);
                    if instance["savedDevice"].is_object() {
                        visible["savedDevice"] = select(&instance["savedDevice"], DEVICE);
                    }
                    if let Some(actions) = instance["preActions"].as_array() {
                        visible["preActions"] = Array(
                            actions
                                .iter()
                                .filter(|a| a["id"].is_string())
                                .map(|action| {
                                    let mut public = select(
                                        action,
                                        &[
                                            "id",
                                            "enabled",
                                            "customName",
                                            "waitForExit",
                                            "skipIfRunning",
                                        ],
                                    );
                                    public["program"] = json!(format!(
                                        "registered:{}",
                                        action["id"].as_str().unwrap_or_default()
                                    ));
                                    public["args"] = json!("");
                                    public["useCmd"] = json!(false);
                                    public
                                })
                                .collect(),
                        );
                    }
                    visible["tasks"] = Array(
                        instance["tasks"]
                            .as_array()
                            .into_iter()
                            .flatten()
                            .map(|task| task_view(task, self.interface()))
                            .collect(),
                    );
                    visible
                })
                .collect(),
        );
        view
    }

    /// Merge a complete ordered instance selection against exactly its base revision.
    pub fn apply_web(&self, change: ConfigChange) -> Result<CommitReceipt, CommitError> {
        self.apply_web_inner(change, true, false)
    }

    pub fn apply_web_with_access(
        &self,
        change: ConfigChange,
        manage: bool,
    ) -> Result<CommitReceipt, CommitError> {
        self.apply_web_inner(change, manage, false)
    }

    /// Import a portable configuration while preserving this device's local consent & notice records.
    pub fn import_web(&self, change: ConfigChange) -> Result<CommitReceipt, CommitError> {
        self.apply_web_inner(change, true, true)
    }

    fn apply_web_inner(
        &self,
        change: ConfigChange,
        manage: bool,
        preserve_local_consent: bool,
    ) -> Result<CommitReceipt, CommitError> {
        let snapshot = self.snapshot();
        if change.revision != snapshot.revision {
            return Err(Conflict {
                actual: snapshot.revision,
            });
        }
        let config = change.merge(&snapshot.value, self.interface(), manage, preserve_local_consent)?;
        let mut receipt = self.write_revision(change.revision, Replace(config))?;
        receipt
            .status
            .locked_secrets
            .retain(|e| !matches!(e.scope, ExternalNotification { .. }));
        receipt.status.store_error = None;
        Ok(receipt)
    }
}

impl ConfigChange {
    /// Validate the complete edit against the host snapshot before opening a write transaction.
    fn merge(
        &self,
        previous_config: &Value,
        project: Option<&Value>,
        manage: bool,
        preserve_local_consent: bool,
    ) -> Result<Value, CommitError> {
        let incoming = &self.config;
        if !incoming["settings"].is_object() {
            return Err(Invalid("缺少设置"));
        }
        let incoming_settings = &incoming["settings"];
        for key in [
            "helpImproveSoftware",
            "helpImproveUsageTelemetry",
            "helpImproveCoastalSamples",
        ] {
            if let Some(val) = incoming_settings.get(key) {
                if !val.is_boolean() {
                    return Err(Invalid("遥测开关必须为布尔值"));
                }
            }
        }
        if !preserve_local_consent {
            if let Some(consent) = incoming_settings.get("consentRecord") {
                validate_consent_record(consent)?;
            }
            if let Some(acks) = incoming_settings.get("acknowledgedAnnouncements") {
                validate_acknowledged_announcements(acks)?;
            }
        }
        let mut config = previous_config.clone();
        let previous_consent = config["settings"].get("consentRecord").cloned();
        let previous_acks = config["settings"].get("acknowledgedAnnouncements").cloned();
        let previous_setup_version = config["settings"].get("setupVersion").cloned();
        replace(&mut config, incoming, ROOT);
        replace(&mut config["settings"], incoming_settings, SETTINGS);
        if preserve_local_consent {
            if let Some(settings_obj) = config["settings"].as_object_mut() {
                match previous_consent {
                    Some(v) => {
                        settings_obj.insert("consentRecord".to_owned(), v);
                    }
                    None => {
                        settings_obj.remove("consentRecord");
                    }
                }
                match previous_acks {
                    Some(v) => {
                        settings_obj.insert("acknowledgedAnnouncements".to_owned(), v);
                    }
                    None => {
                        settings_obj.remove("acknowledgedAnnouncements");
                    }
                }
                if let Some(prev_ver) = previous_setup_version {
                    settings_obj.insert("setupVersion".to_owned(), prev_ver);
                }
            }
            // Importing a config must never enable telemetry without valid local consent.
            let local_consent = config["settings"].get("consentRecord").cloned();
            if local_consent.as_ref().and_then(|v| validate_consent_record(v).ok()).is_none() {
                config["settings"]["helpImproveSoftware"] = json!(false);
                config["settings"]["helpImproveUsageTelemetry"] = json!(false);
                config["settings"]["helpImproveCoastalSamples"] = json!(false);
            } else if let Some(telemetry) = local_consent
                .as_ref()
                .and_then(|v| v.get("telemetry"))
            {
                let d = config["settings"]["helpImproveSoftware"].as_bool().unwrap_or(false)
                    && telemetry["diagnostics"].as_bool().unwrap_or(false);
                let u = config["settings"]["helpImproveUsageTelemetry"].as_bool().unwrap_or(false)
                    && telemetry["usageTelemetry"].as_bool().unwrap_or(false);
                let c = config["settings"]["helpImproveCoastalSamples"].as_bool().unwrap_or(false)
                    && telemetry["coastalSamples"].as_bool().unwrap_or(false);
                config["settings"]["helpImproveSoftware"] = json!(d);
                config["settings"]["helpImproveUsageTelemetry"] = json!(u);
                config["settings"]["helpImproveCoastalSamples"] = json!(c);
            }
        } else if let Some(telemetry) = incoming_settings
            .get("consentRecord")
            .and_then(|v| v.get("telemetry"))
        {
            // Keep top-level helpImprove* switches aligned with submitted consent choices
            // so legacy `true` values are explicitly cleared when the user declines via WebUI.
            if let Some(d) = telemetry.get("diagnostics").and_then(Value::as_bool) {
                config["settings"]["helpImproveSoftware"] = json!(d);
            }
            if let Some(u) = telemetry.get("usageTelemetry").and_then(Value::as_bool) {
                config["settings"]["helpImproveUsageTelemetry"] = json!(u);
            }
            if let Some(c) = telemetry.get("coastalSamples").and_then(Value::as_bool) {
                config["settings"]["helpImproveCoastalSamples"] = json!(c);
            }
        }
        // Older clients omit the clock setting. Keep the host's selection in that case.
        if let Some(server) = incoming["settings"].get("gameServer") {
            match server.as_str() {
                Some("cn" | "asia" | "us" | "eu" | "cht") => {
                    config["settings"]["gameServer"] = server.clone();
                }
                _ => return Err(Invalid("未知游戏区服")),
            }
        }
        let notify = &incoming["settings"]["externalNotification"];
        if notify.is_object() {
            config["settings"]["externalNotification"] =
                notifications(&config["settings"]["externalNotification"], notify)?;
        }
        let mirror = &incoming["settings"]["mirrorChyan"];
        if mirror.is_object() {
            replace(&mut config["settings"]["mirrorChyan"], mirror, UPDATE);
        }
        merge_options(
            &mut config["globalOptionValues"],
            &incoming["globalOptionValues"],
            project,
        )?;
        let mut instances = Vec::new();
        for selection in unique(&incoming["instances"])? {
            let mut instance = previous(&config["instances"], selection);
            if !selection["name"].is_string() && instance["id"].is_null() {
                return Err(Invalid("缺少实例名称"));
            }
            schedules(&selection["schedulePolicies"])?;
            for (key, scope) in [
                ("controllerName", "controller"),
                ("resourceName", "resource"),
            ] {
                if let Some(name) = selection[key].as_str().filter(|s| !s.is_empty()) {
                    if instance[key] != name
                        && !project
                            .and_then(|p| p[scope].as_array())
                            .is_some_and(|defs| defs.iter().any(|d| d["name"] == name))
                    {
                        return Err(Invalid("未知控制器或资源"));
                    }
                }
            }
            replace(&mut instance, selection, INSTANCE);
            if selection["savedDevice"].is_object() {
                replace(
                    &mut instance["savedDevice"],
                    &selection["savedDevice"],
                    DEVICE,
                );
            } else if instance["savedDevice"].is_object() {
                replace(&mut instance["savedDevice"], &Null, DEVICE);
            }
            if selection["preActions"].is_array() {
                let mut actions = Vec::new();
                for chosen in unique(&selection["preActions"])? {
                    let mut registered = previous(&instance["preActions"], chosen);
                    if registered["id"].is_null() {
                        let source = chosen["program"]
                            .as_str()
                            .and_then(|value| value.strip_prefix("registered:"))
                            .ok_or(Invalid("前置程序未在宿主登记"))?;
                        let mut matching = previous_config["instances"]
                            .as_array()
                            .into_iter()
                            .flatten()
                            .flat_map(|i| i["preActions"].as_array().into_iter().flatten())
                            .filter(|a| a["id"] == source);
                        registered = matching.next().ok_or(Invalid("未知前置程序"))?.clone();
                        if matching.next().is_some() {
                            return Err(Invalid("前置程序标识冲突"));
                        }
                        registered["id"] = chosen["id"].clone();
                    }
                    replace(
                        &mut registered,
                        chosen,
                        &["enabled", "customName", "waitForExit", "skipIfRunning"],
                    );
                    actions.push(registered);
                }
                instance["preActions"] = Array(actions);
            }
            let mut tasks = Vec::new();
            for task in unique(&selection["tasks"])? {
                let mut saved = previous(&instance["tasks"], task);
                if !task["enabled"].is_boolean() {
                    return Err(Invalid("任务启用状态无效"));
                }
                if saved["id"].is_null()
                    || canonical_task_name(&saved["taskName"])
                        != canonical_task_name(&task["taskName"])
                {
                    let name = task["taskName"].as_str().ok_or(Invalid("缺少任务名称"))?;
                    let (scope, entry) = match name {
                        "__MXU_PRETASK__start_game" | "__MXU_PRETASK__start_game_macos" => {
                            ("task", "start_game")
                        }
                        _ => name
                            .strip_prefix("__MXU_PRETASK__")
                            .map_or(("task", name), |n| ("pretask", n)),
                    };
                    let declared = project
                        .and_then(|p| p[scope].as_array())
                        .is_some_and(|defs| defs.iter().any(|def| def["name"] == entry));
                    if !declared || !task["taskName"].is_string() {
                        return Err(Invalid("未知项目任务"));
                    }
                    saved = json!({});
                }
                replace(&mut saved, task, TASK);
                merge_options(&mut saved["optionValues"], &task["optionValues"], project)?;
                tasks.push(saved);
            }
            instance["tasks"] = Array(tasks);
            instances.push(instance);
        }
        config["instances"] = Array(instances);
        if !manage && !access::unchanged(previous_config, &config, project) {
            return Err(Invalid("请在宿主或通过本机回环管理凭证"));
        }
        Ok(config)
    }
}

fn validate_consent_record(value: &Value) -> Result<(), CommitError> {
    let Some(obj) = value.as_object() else {
        return Err(Invalid("协议确认记录格式无效"));
    };
    let version_ok = obj
        .get("policyVersion")
        .and_then(Value::as_str)
        .is_some_and(|s| !s.trim().is_empty() && s.len() <= 32);
    let confirmed_ok = obj
        .get("confirmedAt")
        .and_then(Value::as_str)
        .is_some_and(|s| !s.trim().is_empty() && s.len() <= 64);
    let telemetry_ok = obj
        .get("telemetry")
        .and_then(Value::as_object)
        .is_some_and(|t| {
            t.get("diagnostics").and_then(Value::as_bool).is_some()
                && t.get("usageTelemetry").and_then(Value::as_bool).is_some()
                && t.get("coastalSamples").and_then(Value::as_bool).is_some()
        });
    if !(version_ok && confirmed_ok && telemetry_ok) {
        return Err(Invalid("协议确认记录字段无效"));
    }
    Ok(())
}

fn validate_acknowledged_announcements(value: &Value) -> Result<(), CommitError> {
    let Some(map) = value.as_object() else {
        return Err(Invalid("公告已读记录格式无效"));
    };
    if map.len() > 256 {
        return Err(Invalid("公告已读记录数量过多"));
    }
    for (id, entry) in map {
        if id.trim().is_empty() || id.len() > 128 {
            return Err(Invalid("公告标识无效"));
        }
        let Some(obj) = entry.as_object() else {
            return Err(Invalid("公告已读条目格式无效"));
        };
        let version_ok = obj.get("version").is_some_and(|v| {
            v.is_number() || v.as_str().is_some_and(|s| !s.trim().is_empty() && s.len() <= 64)
        });
        let ack_ok = obj
            .get("acknowledgedAt")
            .and_then(Value::as_str)
            .is_some_and(|s| !s.trim().is_empty() && s.len() <= 64);
        let app_ver_ok = obj.get("appVersion").is_none_or(|v| {
            v.is_null() || v.as_str().is_some_and(|s| s.len() <= 64)
        });
        if !(version_ok && ack_ok && app_ver_ok) {
            return Err(Invalid("公告已读条目字段无效"));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Local;
    use serde_json::{from_value, Result as JsonResult};
    use std::{
        env::temp_dir,
        fs::{create_dir_all, remove_dir_all, write},
        process::id as process_id,
    };
    #[test]
    fn exclude_secret_and_local_input_fields() {
        let project = json!({"option":{"form":{"type":"input","inputs":[{"name":"password","password":true},{"name":"path","input_type":"file"},{"name":"label"}]}}});
        let task = json!({"optionValues":{"form":{"type":"input","values":{"password":"secret","path":"secret","label":"visible"},"encryptedValues":{"password":"secret"}}}});
        let view = task_view(&task, Some(&project));
        assert!(!view.to_string().contains("secret"));
        assert_eq!(view["optionValues"]["form"]["values"]["label"], "visible");
    }

    #[test]
    fn delivery_projection_keeps_bot_command_switch() {
        let delivery = select(
            &json!({"enable":true,"botCommands":false,"qqCommands":true,"secret":"hidden"}),
            crate::channel_fields::DELIVERY_FIELDS,
        );
        assert_eq!(delivery["botCommands"], false);
        assert!(delivery.get("qqCommands").is_none());
        assert!(delivery.get("secret").is_none());
    }

    #[test]
    fn legacy_qq_commands_opt_out_survives_web_round_trip() {
        let dir = temp_dir().join(format!(
            "maapetit-bot-legacy-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&dir, &dir);
        store
            .save_config(
                0,
                json!({
                    "version":"1.0",
                    "instances":[],
                    "settings":{"externalNotification":{
                        "delivery":{"enable":true,"qqCommands":false},
                        "configs":[]
                    }}
                }),
            )
            .unwrap();
        let config = store.web_config()["config"].take();
        let delivery = &config["settings"]["externalNotification"]["delivery"];
        assert_eq!(delivery["botCommands"], false);
        assert!(delivery.get("qqCommands").is_none());
        store
            .apply_web(ConfigChange {
                _locks: None,
                revision: 1,
                config,
                change: None,
            })
            .unwrap();
        let saved = &store.snapshot().value["settings"]["externalNotification"]["delivery"];
        assert_eq!(saved["botCommands"], false);
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn web_save_preserves_omitted_bot_command_authorization() {
        let dir = temp_dir().join(format!(
            "maapetit-bot-omit-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&dir, &dir);
        store
            .save_config(
                0,
                json!({
                    "version":"1.0",
                    "instances":[],
                    "settings":{"externalNotification":{
                        "delivery":{"enable":true,"botCommands":false},
                        "configs":[]
                    }}
                }),
            )
            .unwrap();
        let mut config = store.web_config()["config"].take();
        config["settings"]["externalNotification"]["delivery"]
            .as_object_mut()
            .unwrap()
            .remove("botCommands");
        store
            .apply_web(ConfigChange {
                _locks: None,
                revision: 1,
                config,
                change: None,
            })
            .unwrap();
        assert_eq!(
            store.snapshot().value["settings"]["externalNotification"]["delivery"]["botCommands"],
            false
        );
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn web_cannot_import_a_desktop_grant_or_channel() {
        let saved = json!({"configs":[],"delivery":{}});
        let forged = json!({"id":"desktop","type":"systemNotification","enabled":true});
        assert!(notifications(&saved, &json!({"configs":[forged]})).is_err());
        let edit = json!({"configs":[],"systemNotification":true,
            "delivery":{"enable":true,"systemNotification":true,"desktop":true}});
        let result = notifications(&saved, &edit).unwrap();
        assert!(result.get("systemNotification").is_none());
        assert!(result["delivery"].get("systemNotification").is_none());
        assert!(result["delivery"].get("desktop").is_none());
    }

    #[test]
    fn web_delivery_rejects_non_boolean_bot_command_switches() {
        let saved = json!({"configs":[],"delivery":{}});
        for delivery in [
            json!({"botCommands":null}),
            json!({"qqCommands":null}),
            json!({"botControl":null}),
            json!({"botCommands":"false"}),
            json!({"qqCommands":0}),
            json!({"botControl":"true"}),
        ] {
            let incoming = json!({"configs":[],"delivery":delivery});
            assert!(matches!(notifications(&saved, &incoming), Err(Invalid(_))));
        }
    }

    #[test]
    fn web_delivery_defaults_omitted_bot_switches_to_false_and_preserves_opt_in() {
        let empty = json!({"configs":[],"delivery":{}});
        let saved_empty = notifications(&empty, &json!({"configs":[],"delivery":{}})).unwrap();
        assert_eq!(saved_empty["delivery"]["botCommands"], false);
        assert_eq!(saved_empty["delivery"]["botControl"], false);

        let opted_in = json!({"configs":[],"delivery":{"botCommands":true,"botControl":true}});
        let preserved = notifications(&opted_in, &json!({"configs":[],"delivery":{}})).unwrap();
        assert_eq!(preserved["delivery"]["botCommands"], true);
        assert_eq!(preserved["delivery"]["botControl"], true);
    }

    #[test]
    fn projection_falls_back_from_null_new_switch_to_legacy() {
        let delivery =
            delivery_view(&json!({"botCommands":null,"qqCommands":false,"botControl":null}));
        assert_eq!(delivery["botCommands"], false);
        assert!(delivery.get("qqCommands").is_none());
        assert!(delivery.get("botControl").is_none());
    }

    #[test]
    fn web_round_trip_keeps_bot_command_switch_off() {
        let dir = temp_dir().join(format!(
            "maapetit-bot-switch-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&dir, &dir);
        store
            .save_config(
                0,
                json!({
                    "version":"1.0",
                    "instances":[],
                    "settings":{"externalNotification":{
                        "delivery":{"enable":true,"botCommands":false},
                        "configs":[]
                    }}
                }),
            )
            .unwrap();
        let config = store.web_config()["config"].take();
        assert_eq!(
            config["settings"]["externalNotification"]["delivery"]["botCommands"],
            false
        );
        store
            .apply_web(ConfigChange {
                _locks: None,
                revision: 1,
                config,
                change: None,
            })
            .unwrap();
        assert_eq!(
            store.snapshot().value["settings"]["externalNotification"]["delivery"]["botCommands"],
            false
        );
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn edits_follow_declared_types_and_keep_hidden_inputs() {
        let pi = json!({"option":{"form":{"type":"input","inputs":[
            {"name":"path","input_type":"folder"},{"name":"label"}
        ]},"mode":{}}});
        let mut saved = json!({"form":{"type":"input","values":{"path":"local","label":"old"},
            "encryptedValues":{"pwd":"sealed"}},"mode":{"type":"select","caseName":"default"}});
        let mut edit = options(&saved, Some(&pi));
        assert_eq!(edit["mode"], saved["mode"]);
        assert_eq!(edit["form"]["values"], json!({"label":"old"}));
        edit["form"]["values"] = json!({"label":"new","path":"other"});
        merge_options(&mut saved, &edit, Some(&pi)).unwrap();
        assert_eq!(
            saved["form"]["values"],
            json!({"label":"new","path":"local"})
        );
        assert_eq!(saved["form"]["encryptedValues"]["pwd"], "sealed");
        edit["form"] = json!({"type":"switch","value":true});
        assert!(matches!(
            merge_options(&mut saved, &edit, Some(&pi)),
            Err(Invalid(_))
        ));
        assert_eq!(saved["form"]["encryptedValues"]["pwd"], "sealed");
    }

    #[test]
    fn internal_fields_never_round_trip() {
        let dir = temp_dir().join(format!(
            "maapetit-view-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&dir, &dir);
        store.save_config(0,json!({"version":"1","settings":{"mirrorChyan":{"cdk":"secret"},"proxy":{"url":"secret"},"backgroundImage":"secret"},"instances":[{"id":"a","preActions":["secret"],"tasks":[{"id":"b","enabled":false}]}]})).unwrap();
        assert!(!store.web_config().to_string().contains("secret"));
        let invalid: JsonResult<ConfigChange> =
            from_value(json!({"revision":1,"instances":[],"settings":{}}));
        assert!(invalid.is_err());
        store.apply_web(from_value(json!({"revision":1,"config":{"settings":{},"instances":[{"id":"a","tasks":[{"id":"b","enabled":true}]}]}})).unwrap()).unwrap();
        let saved = store.snapshot().value;
        assert_eq!(saved["settings"]["proxy"]["url"], "secret");
        assert_eq!(saved["instances"][0]["tasks"][0]["enabled"], true);
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn first_use_can_create_edit_and_reorder_without_importing_host_actions() {
        let dir = temp_dir().join(format!("maapetit-new-{}", process_id()));
        create_dir_all(&dir).unwrap();
        write(dir.join("interface.json"),r#"{"name":"demo","task":[{"name":"test","entry":"Probe"}],"option":{"mode":{"type":"switch"}}}"#).unwrap();
        let store = AppConfigState::open(&dir, &dir);
        let config = json!({"settings":{"autoRunOnLaunch":true,"autoStartInstanceId":"main","devMode":true},"instances":[{"id":"main","name":"A","preActions":[{"program":"ignored"}],"schedulePolicies":[{"id":"s","enabled":true,"name":"morning","times":["08:30"],"weekdays":[2]}],"tasks":[{"id":"t","taskName":"test","enabled":true,"optionValues":{"mode":{"type":"switch","value":true}}}]},{"id":"b","name":"B","tasks":[]}]});
        let change = |revision, config| ConfigChange {
            _locks: None,
            revision,
            config,
            change: None,
        };
        assert!(matches!(
            store.apply_web(change(0, config.clone())),
            Err(Invalid(_))
        ));
        let mut config = config;
        config["settings"]["gameServer"] = json!("us");
        config["instances"][0]
            .as_object_mut()
            .unwrap()
            .remove("preActions");
        store.apply_web(change(0, config.clone())).unwrap();
        assert!(matches!(
            store.apply_web(change(0, config)),
            Err(Conflict { .. })
        ));
        let mut read = store.web_config()["config"].take();
        assert_eq!(read["settings"]["gameServer"], "us");
        assert_eq!(
            read["instances"][0]["tasks"][0]["optionValues"]["mode"]["value"],
            true
        );
        assert_eq!(
            read["instances"][0]["schedulePolicies"][0]["times"][0],
            "08:30"
        );
        assert!(store.snapshot().value["instances"][0]["preActions"].is_null());
        assert!(store.snapshot().value["settings"]["devMode"].is_null());
        read["settings"]
            .as_object_mut()
            .unwrap()
            .remove("gameServer");
        read["instances"].as_array_mut().unwrap().reverse();
        store.apply_web(change(1, read)).unwrap();
        assert_eq!(store.snapshot().value["settings"]["gameServer"], "us");
        assert_eq!(store.snapshot().value["instances"][0]["id"], "b");
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn copying_registration_never_uses_the_submitted_command_line() {
        let dir = temp_dir().join(format!("maapetit-actions-{}", process_id()));
        let store = AppConfigState::open(&dir, &dir);
        let data = json!({"version":"1.0","instances":[{"id":"a","name":"first","tasks":[],"preActions":[{"id":"known","program":"local.exe","args":"private"}]}],"settings":{}});
        store.save_config(0, data).unwrap();
        let mut config = store.web_config()["config"].take();
        config["instances"][0]["preActions"] = json!([]);
        config["instances"].as_array_mut().unwrap().push(json!({"id":"b","name":"second","tasks":[],"preActions":[{"id":"copy","program":"registered:known","args":"untrusted","useCmd":true}]}));
        store
            .apply_web(ConfigChange {
                _locks: None,
                config,
                change: None,
                revision: 1,
            })
            .unwrap();
        let snapshot = store.snapshot();
        assert_eq!(snapshot.value["instances"][0]["preActions"], json!([]));
        let copied = &snapshot.value["instances"][1]["preActions"][0];
        assert!(copied["args"].as_str().unwrap().starts_with("enc:v2:"));
        assert_eq!(
            store.desktop_config().unwrap()["config"]["instances"][1]["preActions"][0]["args"],
            "private"
        );
        assert_eq!(copied["program"], "local.exe");
        assert!(copied["useCmd"].is_null());
        assert!(!store.web_config().to_string().contains("private"));
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn paired_qq_credentials_survive_web_save_and_reopen_without_web_disclosure() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let store = AppConfigState::acquire(root, root).unwrap();
        let mut config = store.web_config()["config"].take();
        let channel = json!({
            "id":"paired", "type":"qqBot", "enabled":false, "format":"markdown",
            "appId":"123456789", "appSecret":"{{SECRET_77l4khkf}}", "userOpenid":"private-recipient"
        });
        config["settings"]["externalNotification"] = json!({"configs":[channel]});
        store.apply_web(ConfigChange { _locks: None, revision: 0, config, change: None }).unwrap();
        let sealed = store.snapshot();
        assert!(!sealed.value.to_string().contains("pairing-fixture"));
        assert!(sealed.value["settings"]["externalNotification"]["configs"][0]["appSecret"]
            .as_str().unwrap().starts_with("enc:v2:"));
        drop(store);

        let reopened = AppConfigState::acquire(root, root).unwrap();
        let browser = reopened.web_config();
        assert_eq!(browser["config"]["settings"]["externalNotification"]["configs"][0],
            json!({"type":"qqBot", "id":"paired", "enabled":false, "format":"markdown"}));
        assert_eq!(reopened.desktop_config().unwrap()["config"]["settings"]["externalNotification"]["configs"][0], channel);
    }

    #[test]
    fn telegram_incomplete_web_edits_pause_without_retargeting_or_blocking_other_settings() {
        let saved = json!({"configs":[{"id":"tg","type":"telegram","enabled":true,
            "botToken":"stored", "chatId":"-1234", "messageThreadId":"42"}]});
        for field in ["chatId", "messageThreadId", "botToken"] {
            let mut draft = json!({"delivery":{"sendWhenError":false},"configs":[
                {"id":"tg","type":"telegram","enabled":false}
            ]});
            draft["configs"][0][field] = json!("123");
            let next = notifications(&saved, &draft).unwrap();
            let mut paused = saved["configs"][0].clone();
            paused["enabled"] = json!(false);
            assert_eq!(next["configs"][0], paused);
            assert_eq!(next["delivery"]["sendWhenError"], false);
        }
    }

    #[test]
    fn scrubbing_a_plaintext_topic_pauses_the_restored_chat() {
        for topic in [json!("123"), json!(123), Value::Null] {
            let mut target = json!({"id":"tg","type":"telegram","enabled":true,
                "botToken":"enc:v2:token", "chatId":"enc:v2:chat", "messageThreadId":topic});
            crate::redact::strip_credential_fields(&mut target);
            assert_eq!(target["enabled"], false);
            assert!(target.get("messageThreadId").is_none());
            assert_eq!(target["chatId"], "enc:v2:chat");
        }
    }

    #[test]
    fn telegram_web_view_and_backup_hide_destination_and_prevent_token_reuse() {
        let root = temp_dir().join(format!("maapetit-tele-{}", process_id()));
        let store = AppConfigState::open(&root, &root);
        let saved = json!({"configs":[{"id":"tg","type":"telegram","enabled":false,
            "botToken":"synthetic-telegram-secret", "chatId":"-7654321", "messageThreadId":"42"}]});
        let mut backup = json!({"settings":{"externalNotification":saved}});
        let view = store.project_config(&backup);
        crate::redact::strip_credential_fields(&mut backup);
        let mut edit = view["settings"]["externalNotification"].clone();
        assert_eq!(edit["configs"], json!([{"id":"tg","type":"telegram","enabled":false}]));
        assert_eq!(backup["settings"]["externalNotification"]["configs"], edit["configs"]);
        assert_eq!(notifications(&saved, &edit).unwrap()["configs"], saved["configs"]);
        for field in ["botToken", "chatId", "messageThreadId"] {
            for invalid in [Value::Null, json!(42)] {
                let mut broken = saved.clone();
                broken["configs"][0][field] = invalid;
                assert!(notifications(&saved, &broken).is_err());
            }
        }
        edit["configs"][0]["chatId"] = json!("-12345");
        edit["configs"][0]["enabled"] = json!(true);
        assert!(notifications(&saved, &edit).is_err());
        edit["configs"][0]["botToken"] = json!("new-token");
        let replaced = notifications(&saved, &edit).unwrap();
        assert!(replaced["configs"][0].get("messageThreadId").is_none());
    }

    #[test]
    fn serverchan_max_send_key_is_hidden_and_preserved_on_web_edits() {
        let root = temp_dir().join(format!("maapetit-serverchan-{}", process_id()));
        let store = AppConfigState::open(&root, &root);
        let key = "scx-310529-Ab3Ab3Ab3Ab3Ab3Ab3Ab3Ab3";
        let replacement = "scx-314159-Qw8Er7Ty6Ui5Op4As3Df2Gh1";
        assert_eq!(key.rsplit_once('-').unwrap().1.len(), 24);
        assert_eq!(replacement.rsplit_once('-').unwrap().1.len(), 24);
        let saved =
            json!({"configs":[{"id":"scm","type":"serverChanMax","enabled":false,"sendKey":key}]});
        let view = store.project_config(&json!({"settings":{"externalNotification":saved}}));
        assert_eq!(
            view["settings"]["externalNotification"]["configs"][0],
            json!({"id":"scm","type":"serverChanMax","enabled":false})
        );
        assert!(!view.to_string().contains(key));

        let mut edit = view["settings"]["externalNotification"].clone();
        edit["configs"][0]["enabled"] = json!(true);
        edit["configs"][0]["sendKey"] = json!("");
        let preserved = notifications(&saved, &edit).unwrap();
        assert_eq!(preserved["configs"][0]["sendKey"], key);
        assert_eq!(preserved["configs"][0]["enabled"], true);

        edit["configs"][0]["sendKey"] = json!(replacement);
        let replaced = notifications(&saved, &edit).unwrap();
        assert_eq!(replaced["configs"][0]["sendKey"], replacement);
    }

    #[test]
    fn backup_redaction_removes_serverchan_max_send_key() {
        let key = "scx-310529-Ab3Ab3Ab3Ab3Ab3Ab3Ab3Ab3";
        let mut value = json!({"settings":{"externalNotification":{"configs":[{
            "id":"scm","type":"serverChanMax","sendKey":key
        }]}}});
        assert!(value.to_string().contains(key));
        crate::redact::strip_credential_fields(&mut value);
        assert!(value["settings"]["externalNotification"]["configs"][0]
            .get("sendKey")
            .is_none());
        assert!(!value.to_string().contains(key));
    }

    #[test]
    fn disabled_channels_round_trip_and_can_be_edited_without_reentering_secrets() {
        let root = temp_dir().join(format!("maapetit-channels-{}", process_id()));
        let store = AppConfigState::open(&root, &root);
        let saved = json!({"configs":[{"id":"a","type":"customWebhook","enabled":false,
            "url":"original","headers":"private","body":"old"}]});
        let view = store.project_config(&json!({"settings":{"externalNotification":saved}}));
        let mut edit = view["settings"]["externalNotification"].clone();
        assert_eq!(
            edit["configs"][0],
            json!({"id":"a","type":"customWebhook","enabled":false})
        );
        edit["configs"][0]["enabled"] = json!(true);
        edit["configs"][0]["body"] = json!("new");
        edit["configs"][0]["headers"] = json!("");
        let result = notifications(&saved, &edit).unwrap();
        assert_eq!(
            result["configs"][0],
            json!({"id":"a","type":"customWebhook","enabled":true,
            "url":"original","headers":"private","body":"new"})
        );
    }

    #[test]
    fn legacy_channels_follow_the_original_slot_without_claiming_explicit_ids() {
        let reserved = "__legacy_channel_idx_0__";
        let saved = json!({"configs":[
            {"type":"customWebhook","url":"first","headers":"private"},
            {"type":"customWebhook","id":reserved,"url":"explicit"},
            {"type":"customWebhook","id":"","url":"last"}
        ]});
        let mut edit = json!({"configs":[
            {"type":"customWebhook","id":"","legacyChannelIndex":2,"url":""},
            {"type":"customWebhook","id":reserved,"url":""},
            {"type":"customWebhook","id":"","legacyChannelIndex":0,"url":""}
        ]});
        let merged = notifications(&saved, &edit).unwrap();
        for (new, old) in [(0, 2), (1, 1), (2, 0)] {
            assert_eq!(merged["configs"][new], saved["configs"][old]);
        }
        edit["configs"][2]["url"] = json!("replacement");
        let updated = notifications(&saved, &edit).unwrap();
        assert!(updated["configs"][2].get("headers").is_none());
        assert!(updated["configs"][2].get("legacyChannelIndex").is_none());
        for slot in [1, 2, 99] {
            edit["configs"][2]["legacyChannelIndex"] = json!(slot);
            assert!(notifications(&saved, &edit).is_err());
        }
        edit["configs"][2]["legacyChannelIndex"] = json!(0);
        edit["configs"][2]["type"] = json!("qqBot");
        assert!(notifications(&saved, &edit).is_err());
    }

    #[test]
    fn ambiguous_web_channel_cannot_inherit_the_first_matching_secret() {
        let saved = json!({"configs":[
            {"type":"customWebhook","id":"same","url":"first"},
            {"type":"customWebhook","id":"same","url":"second"}
        ]});
        let edit = json!({"configs":[{"type":"customWebhook","id":"same","url":""}]});
        assert!(notifications(&saved, &edit).is_err());
    }

    #[test]
    fn blank_web_credentials_preserve_only_the_original_channel() {
        for (kind, key) in [
            ("qqBot", "appSecret"),
            ("customWebhook", "url"),
            ("serverChanMax", "sendKey"),
        ] {
            let saved = json!({"configs":[{"type":kind,"id":"a",(key):"private"}]});
            for blank in ["", "  "] {
                let input = json!({"configs":[{"type":kind,"id":"a",(key):blank}]});
                assert_eq!(
                    notifications(&saved, &input).unwrap()["configs"][0][key],
                    "private"
                );
            }
            let mut backup = saved.clone();
            crate::redact::strip_credential_fields(&mut backup);
            assert!(!backup.to_string().contains("private"));
        }
    }

    #[test]
    fn hidden_headers_survive_reload_but_never_move_to_a_new_destination() {
        let saved = json!({"configs":[{"id":"a","type":"customWebhook","url":"original","headers":"private"}]});
        let mut browser = json!({"configs":[{"id":"a","type":"customWebhook","url":""}]});
        assert_eq!(
            notifications(&saved, &browser).unwrap()["configs"][0]["headers"],
            "private"
        );
        browser["configs"][0]["url"] = json!("replacement");
        assert!(notifications(&saved, &browser).unwrap()["configs"][0]["headers"].is_null());
    }

    #[test]
    fn backup_catalog_never_returns_an_unrelated_file_or_private_fields() {
        let dir = temp_dir().join(format!("maapetit-backup-{}", process_id()));
        let store = AppConfigState::open(&dir, &dir);
        store.save_config(0,json!({"version":"1.0","instances":[],"settings":{"proxy":{"url":"private"},"externalNotification":{"configs":[{"url":"private"}]}}})).unwrap();
        let id = store.backup().unwrap();
        assert!(store.backup_names().contains(&id));
        assert!(!store
            .export_config(Some(&id))
            .unwrap()
            .to_string()
            .contains("private"));
        assert!(store.export_config(Some("../config/mxu.json")).is_err());
        remove_dir_all(dir).unwrap();
    }

    #[test]
    fn web_save_preserves_local_start_game_path_when_migrating_legacy_pretask_name() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
        let data = temp_dir().join(format!(
            "maapetit-start-game-web-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&root, &data);
        store
            .save_config(
                0,
                json!({
                    "version": "1.0",
                    "settings": {},
                    "instances": [{
                        "id": "a",
                        "tasks": [{
                            "id": "sg1",
                            "taskName": "__MXU_PRETASK__start_game",
                            "enabled": true,
                            "optionValues": {
                                "StartGameProgram": {"type": "input", "values": {"path": "D:/HYP/launcher.exe"}},
                                "StartGameTimeout": {"type": "input", "values": {"seconds": "900"}}
                            }
                        }]
                    }]
                }),
            )
            .unwrap();
        store
            .apply_web(
                from_value(json!({
                    "revision": 1,
                    "config": {
                        "settings": {},
                        "instances": [{
                            "id": "a",
                            "tasks": [{
                                "id": "sg1",
                                "taskName": "start_game",
                                "enabled": true,
                                "optionValues": {
                                    "StartGameProgram": {"type": "input", "values": {}},
                                    "StartGameTimeout": {"type": "input", "values": {"seconds": "300"}}
                                }
                            }]
                        }]
                    }
                }))
                .unwrap(),
            )
            .unwrap();
        let saved = store.snapshot();
        let task = &saved.value["instances"][0]["tasks"][0];
        assert_eq!(task["taskName"], "start_game");
        assert_eq!(
            task["optionValues"]["StartGameProgram"]["values"]["path"],
            "D:/HYP/launcher.exe"
        );
        assert_eq!(
            task["optionValues"]["StartGameTimeout"]["values"]["seconds"],
            "300"
        );
        remove_dir_all(data).unwrap();
    }

    #[test]
    fn export_strips_consent_import_preserves_local_and_web_decline_clears_legacy_true() {
        let dir = temp_dir().join(format!(
            "maapetit-consent-web-{}-{}",
            process_id(),
            Local::now().timestamp_micros()
        ));
        let store = AppConfigState::open(&dir, &dir);
        // Simulate legacy user config with old default-on telemetry and no consentRecord.
        store
            .save_config(
                0,
                json!({
                    "version": "1.0",
                    "instances": [],
                    "settings": {
                        "setupVersion": 1,
                        "helpImproveSoftware": true,
                        "helpImproveUsageTelemetry": true,
                        "helpImproveCoastalSamples": true
                    }
                }),
            )
            .unwrap();

        // Malformed consentRecord is rejected by apply_web.
        assert!(store
            .apply_web(
                from_value(json!({
                    "revision": 1,
                    "config": {
                        "settings": {
                            "consentRecord": {"policyVersion": "1.0"}
                        },
                        "instances": []
                    }
                }))
                .unwrap(),
            )
            .is_err());

        // WebUI user clicks "Decline All": even if top-level helpImprove* were omitted,
        // apply_web aligns them with consentRecord.telemetry (all false) so legacy true is cleared!
        store
            .apply_web(
                from_value(json!({
                    "revision": 1,
                    "config": {
                        "settings": {
                            "setupVersion": 2,
                            "consentRecord": {
                                "policyVersion": "1.0",
                                "confirmedAt": "2026-12-22T04:00:00.000Z",
                                "telemetry": {
                                    "diagnostics": false,
                                    "usageTelemetry": false,
                                    "coastalSamples": false
                                }
                            },
                            "acknowledgedAnnouncements": {
                                "notice-1": {
                                    "version": 1,
                                    "acknowledgedAt": "2026-12-22T04:00:00.000Z"
                                }
                            }
                        },
                        "instances": []
                    }
                }))
                .unwrap(),
            )
            .unwrap();

        let after_decline = store.snapshot();
        assert_eq!(after_decline.value["settings"]["helpImproveSoftware"], false);
        assert_eq!(after_decline.value["settings"]["helpImproveUsageTelemetry"], false);
        assert_eq!(after_decline.value["settings"]["helpImproveCoastalSamples"], false);

        // export_config MUST NOT leak consentRecord or acknowledgedAnnouncements.
        let exported = store.export_config(None).unwrap();
        assert!(exported["settings"].get("consentRecord").is_none());
        assert!(exported["settings"].get("acknowledgedAnnouncements").is_none());

        // import_web from a backup/third-party file MUST preserve local consentRecord & acks
        // and MUST NOT flip telemetry back on against local refusal.
        store
            .import_web(
                from_value(json!({
                    "revision": after_decline.revision,
                    "config": {
                        "settings": {
                            "setupVersion": 1,
                            "helpImproveSoftware": true,
                            "helpImproveUsageTelemetry": true,
                            "helpImproveCoastalSamples": true,
                            "consentRecord": {
                                "policyVersion": "1.0",
                                "confirmedAt": "1999-01-01T00:00:00.000Z",
                                "telemetry": {
                                    "diagnostics": true,
                                    "usageTelemetry": true,
                                    "coastalSamples": true
                                }
                            }
                        },
                        "instances": []
                    }
                }))
                .unwrap(),
            )
            .unwrap();

        let after_import = store.snapshot();
        assert_eq!(
            after_import.value["settings"]["consentRecord"]["confirmedAt"],
            "2026-12-22T04:00:00.000Z"
        );
        assert!(after_import.value["settings"]["acknowledgedAnnouncements"]["notice-1"].is_object());
        assert_eq!(after_import.value["settings"]["helpImproveSoftware"], false);
        assert_eq!(after_import.value["settings"]["helpImproveUsageTelemetry"], false);
        assert_eq!(after_import.value["settings"]["helpImproveCoastalSamples"], false);

        remove_dir_all(dir).unwrap();
    }
}
