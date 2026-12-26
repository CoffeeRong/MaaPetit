//! Only an explicitly reviewed map plan can be saved for a standalone task.
use super::{planner::Planner, read_json_limited, resolve_island_dir, IslandSummary};
use maapetit_storage::{get_app_data_dir, write_atomic};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::PathBuf;

#[derive(Clone, Copy, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PatrolKind {
    Logging,
}

impl PatrolKind {
    fn file(self, status: bool) -> Result<PathBuf, String> {
        let stem = match self {
            Self::Logging => "island_logging",
        };
        let name = if status {
            format!("{stem}_status.json")
        } else {
            format!("{stem}.json")
        };
        Ok(get_app_data_dir()?.join("cache/runtime").join(name))
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    island_id: String,
    map_revision: String,
    overrides_revision: u64,
    kind: PatrolKind,
    species: String,
    area: Option<[f64; 4]>,
    excluded: Vec<String>,
    limit: u16,
    auto_eat: bool,
}

impl Selection {
    fn check(&self, live: bool) -> Result<(), String> {
        let map = IslandSummary::load(&self.island_id)?;
        let dir = resolve_island_dir(&self.island_id)?;
        let edits = read_json_limited(&dir.join("user_overrides.json"))?
            .and_then(|v| v["revision"].as_u64())
            .unwrap_or_default();
        if !map.has_grid
            || map.map_revision.is_empty()
            || self.map_revision != map.map_revision
            || edits != self.overrides_revision
        {
            return Err("MapChanged".into());
        }
        if live && !map.has_scan {
            return Err("ScanRequired".into());
        }
        Ok(())
    }

    fn save(&self, response: &Value, token: &str) -> Result<(), String> {
        let saved = self.confirm(response, token)?;
        let dest = self.kind.file(false)?;
        if let Some(parent) = dest.parent() {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        write_atomic(
            &dest,
            &serde_json::to_vec(&saved).map_err(|e| e.to_string())?,
        )
        .map_err(|e| e.to_string())
    }

    fn confirm(&self, response: &Value, reviewed: &str) -> Result<Value, String> {
        if reviewed.is_empty()
            || response["token"] != reviewed
            || !response["sites"]
                .as_array()
                .is_some_and(|items| items.iter().any(|s| s["order"].is_u64()))
        {
            return Err("PatrolChanged".into());
        }
        Ok(json!({"selection":self, "token":reviewed}))
    }
}

#[tauri::command]
pub async fn preview_island_patrol(
    selection: Selection,
    reviewed: Option<String>,
) -> Result<Value, String> {
    selection.check(reviewed.is_some())?;
    let plan = Planner::Patrol.run(&selection).await?;
    selection.check(reviewed.is_some())?;
    if let Some(token) = reviewed {
        selection.save(&plan, &token)?;
    }
    Ok(plan)
}

fn matching(saved: Value, status: Option<Value>, id: &str, revision: &str) -> Value {
    let plan = &saved["selection"];
    if plan["island_id"] != id || plan["map_revision"] != revision {
        return json!({"other":true});
    }
    if serde_json::from_value::<Selection>(plan.clone()).is_err()
        || saved["token"].as_str().is_none_or(str::is_empty)
    {
        return Value::Null;
    }
    let receipt = status.filter(|s| {
        s["token"].is_string()
            && s["token"] == saved["token"]
            && s["island_id"] == id
            && s["map_revision"] == revision
            && s["records"].is_object()
            && s["state"].is_string()
            && s["done"].is_u64()
            && s["elapsedMs"].is_u64()
    });
    json!({"selection":plan,"token":saved["token"],"status":receipt})
}

#[tauri::command]
pub fn read_island_patrol(
    kind: PatrolKind,
    island_id: String,
    map_revision: String,
) -> Result<Value, String> {
    let Some(saved) = read_json_limited(&kind.file(false)?)? else {
        return Ok(Value::Null);
    };
    let status = read_json_limited(&kind.file(true)?)?;
    Ok(matching(saved, status, &island_id, &map_revision))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn never_publish_unreviewed_or_empty_patrol() {
        let selection: Selection = serde_json::from_value(json!({
            "island_id":"id", "map_revision":"v", "overrides_revision":1, "kind":"logging",
            "species":"plain","excluded":[],"limit":5,"auto_eat":false
        }))
        .unwrap();
        let plan = json!({"token":"ok","sites":[{"order":1}]});
        assert!(selection.confirm(&plan, "old").is_err());
        assert!(selection
            .confirm(&json!({"token":"ok","sites":[]}), "ok")
            .is_err());
        let saved = selection.confirm(&plan, "ok").unwrap();
        assert_eq!(matching(saved.clone(), None, "other", "v")["other"], true);
        let mut invalid = saved.clone();
        invalid["selection"]["excluded"] = json!(true);
        assert!(matching(invalid, None, "id", "v").is_null());
        let receipt = json!({"island_id":"id","map_revision":"v","token":"ok",
            "state":"completed","records":{},"done":1,"elapsedMs":12});
        assert_eq!(
            matching(saved.clone(), Some(receipt.clone()), "id", "v")["status"],
            receipt
        );
        let mut stale = receipt;
        stale["token"] = json!("old");
        assert!(matching(saved, Some(stale), "id", "v")["status"].is_null());
        assert!(serde_json::from_value::<PatrolKind>(json!("../runtime")).is_err());
    }
}
