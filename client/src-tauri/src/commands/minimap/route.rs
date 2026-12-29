//! The desktop owns the requested itinerary. Only the agent publishes execution progress.
use super::{planner::Planner, read_json_limited, resolve_island_dir, IslandSummary};
use maapetit_storage::{get_app_data_dir, write_atomic};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{path::PathBuf, sync::Mutex};

static OWNER: Mutex<Option<(String, u64)>> = Mutex::new(None);

#[derive(Debug, Serialize, Deserialize)]
pub struct Point {
    x: f64,
    y: f64,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Itinerary {
    island_id: String,
    map_revision: String,
    overrides_revision: u64,
    start: Option<Point>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    search_hint: Option<Point>,
    goals: Vec<Point>,
    passes: u8,
    return_to_start: bool,
    #[serde(default = "default_prefer_stairs")]
    prefer_stairs: bool,
}

fn default_prefer_stairs() -> bool {
    true
}

impl Itinerary {
    fn validate(&self, map: &IslandSummary, edits: u64) -> Result<(), String> {
        if !map.has_grid
            || map.map_revision.is_empty()
            || self.island_id != map.island_id
            || self.map_revision != map.map_revision
            || self.overrides_revision != edits
        {
            return Err("MapChanged".into());
        }
        if !(1..=64).contains(&self.goals.len())
            || !(1..=20).contains(&self.passes)
            || self.goals.len() * usize::from(self.passes) > 256
            || (self.start.is_some() && self.search_hint.is_some())
            || self.goals.iter().chain(self.start.iter()).chain(self.search_hint.iter()).any(|p| {
                !(0.0..map.pano_w as f64).contains(&p.x) || !(0.0..map.pano_h as f64).contains(&p.y)
            })
        {
            return Err("InvalidRoute".into());
        }
        Ok(())
    }

    /// Developer tasks receive one permanent destination. Search hints
    /// belong only to a desktop session and must never be written here.
    fn standalone_target(&self, seq: u64) -> Result<Value, String> {
        let [goal] = self.goals.as_slice() else {
            return Err("InvalidRoute".into());
        };
        if self.start.is_some() || self.search_hint.is_some() || self.passes != 1 || self.return_to_start {
            return Err("InvalidRoute".into());
        }
        Ok(serde_json::json!({
            "seq": seq, "island_id": self.island_id, "map_revision": self.map_revision,
            "overrides_revision": self.overrides_revision, "x": goal.x, "y": goal.y,
            "prefer_stairs": self.prefer_stairs,
        }))
    }

    fn check(&self, live: bool) -> Result<(), String> {
        let map = IslandSummary::load(&self.island_id)?;
        let overrides = resolve_island_dir(&self.island_id)?.join("user_overrides.json");
        let edits = read_json_limited(&overrides)?
            .and_then(|v| v["revision"].as_u64())
            .unwrap_or(0);
        self.validate(&map, edits)?;
        if live && !map.has_scan {
            return Err("ScanRequired".into());
        }
        // All live commands, including route replacements, must start
        // from a measured position. A simulated origin is preview-only.
        if live && self.start.is_some() {
            return Err("InvalidRoute".into());
        }
        Ok(())
    }
}

#[tauri::command]
pub async fn preview_island_route(route: Itinerary) -> Result<Value, String> {
    route.check(false)?;
    let response = Planner::Navigation.run(&route).await?;
    route.check(false)?;
    Ok(response)
}

fn runtime_path(name: &str) -> Result<PathBuf, String> {
    Ok(get_app_data_dir()?.join("cache").join("runtime").join(name))
}

#[tauri::command]
pub fn get_island_route_status(session_id: String) -> Result<Option<Value>, String> {
    let status = read_json_limited(&runtime_path("island_route_status.json")?)?;
    Ok(status.filter(|v| v["session_id"] == session_id))
}

/// Explicitly set the destination consumed by the standalone developer
/// tasks. Reviewing or starting a desktop route must not retarget those tasks.
#[tauri::command]
pub fn save_minimap_target(route: Itinerary) -> Result<(), String> {
    route.check(true)?;
    let path = runtime_path("minimap_nav_target.json")?;
    let _lock = OWNER.lock().map_err(|_| "StaleRequest")?;
    let seq = read_json_limited(&path)?
        .and_then(|v| v["seq"].as_u64())
        .unwrap_or_default();
    let body = route.standalone_target(seq.wrapping_add(1))?;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    write_atomic(
        &path,
        &serde_json::to_vec(&body).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn publish_island_route(
    route: Itinerary,
    session_id: String,
    action: String,
    cursor: u64,
) -> Result<u64, String> {
    route.check(true)?;
    if session_id.is_empty()
        || session_id.len() > 80
        || !session_id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-')
    {
        return Err("StaleRequest".into());
    }
    let mut owner = OWNER.lock().map_err(|_| "StaleRequest")?;
    let seq = match (action.as_str(), owner.as_ref()) {
        ("start" | "locate", _) if cursor == 0 => 1,
        ("skip" | "replace", Some((id, last))) if *id == session_id => {
            let ack = get_island_route_status(session_id.clone())?.ok_or("StaleRequest")?;
            if ack["seq"] != *last
                || ack["state"] != "running"
                || ack["island_id"] != route.island_id
                || ack["map_revision"] != route.map_revision
                || ack["done"]
                    .as_u64()
                    .and_then(|n| n.checked_add(ack["skipped"].as_u64()?))
                    != Some(cursor)
            {
                return Err("StaleRequest".into());
            }
            last + 1
        }
        _ => return Err("StaleRequest".into()),
    };
    let mut body = serde_json::to_value(route).map_err(|e| e.to_string())?;
    body["session_id"] = Value::String(session_id.clone());
    body["action"] = Value::String(action);
    body["cursor"] = Value::from(cursor);
    body["seq"] = Value::from(seq);
    let path = runtime_path("island_route.json")?;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    write_atomic(
        &path,
        &serde_json::to_vec(&body).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())?;
    *owner = Some((session_id, seq));
    Ok(seq)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn stair_preference_defaults_on_and_survives_command_serialization() {
        let mut body = json!({
            "island_id":"i","map_revision":"r","overrides_revision":2,"goals":[{"x":40,"y":20}],
            "passes":1,"return_to_start":false
        });
        let old: Itinerary = serde_json::from_value(body.clone()).unwrap();
        assert!(old.prefer_stairs);
        body["prefer_stairs"] = json!(false);
        let new: Itinerary = serde_json::from_value(body.clone()).unwrap();
        assert_eq!(serde_json::to_value(new).unwrap()["prefer_stairs"], false);
        body["prefer_stairs"] = json!("false");
        assert!(serde_json::from_value::<Itinerary>(body).is_err());
    }

    #[test]
    fn reject_mismatched_map_edits_or_out_of_range_goals() {
        let map = IslandSummary {
            island_id: "i".into(),
            planet_name: "n".into(),
            pano_w: 80,
            pano_h: 40,
            tile_px: 8.0,
            tree_count: 0,
            tree_review_of: None,
            display_bounds: None,
            fruit_count: 0,
            plain_count: 0,
            updated_at: String::new(),
            map_revision: "r".into(),
            map_source: "pano".into(),
            has_scan: true,
            has_grid: true,
            has_preview: true,
            has_terrain: false,
        };
        let mut route: Itinerary = serde_json::from_value(json!({
            "island_id":"i","map_revision":"r","overrides_revision":2,"goals":[{"x":40,"y":20}],
            "passes":1,"return_to_start":false
        }))
        .unwrap();
        assert!(route.validate(&map, 2).is_ok());
        assert_eq!(route.validate(&map, 3).unwrap_err(), "MapChanged");
        route.search_hint = Some(Point { x: 24.5, y: 39.0 });
        assert!(route.validate(&map, 2).is_ok());
        assert_eq!(route.standalone_target(1).unwrap_err(), "InvalidRoute");
        let saved = serde_json::to_value(&route).unwrap();
        assert_eq!(saved["search_hint"]["x"], 24.5);
        assert!(saved["start"].is_null());
        route.start = Some(Point { x: 1.0, y: 2.0 });
        assert_eq!(route.validate(&map, 2).unwrap_err(), "InvalidRoute");
        route.start = None;
        route.search_hint = Some(Point { x: 80.0, y: 10.0 });
        assert_eq!(route.validate(&map, 2).unwrap_err(), "InvalidRoute");
        route.search_hint = None;
        let target = route.standalone_target(9).unwrap();
        assert_eq!(target["seq"], 9);
        assert_eq!(target["x"], 40.0);
        assert!(target.get("search_hint").is_none());
        route.goals[0].y = 40.0;
        assert_eq!(route.validate(&map, 2).unwrap_err(), "InvalidRoute");
        route.goals[0].y = 20.0;
        route.passes = 20;
        route.goals = (0..13).map(|_| Point { x: 8.0, y: 8.0 }).collect();
        assert_eq!(route.validate(&map, 2).unwrap_err(), "InvalidRoute");
        route.passes = 1;
        route.island_id = "other".into();
        assert_eq!(route.validate(&map, 2).unwrap_err(), "MapChanged");
    }
}
