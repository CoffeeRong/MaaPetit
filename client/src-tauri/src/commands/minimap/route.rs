//! The desktop owns the requested itinerary. Only the agent publishes execution progress.
use super::{islands_root_dir, read_json_limited, resolve_island_dir, IslandSummary};
use maapetit_storage::{get_app_data_dir, get_exe_directory, write_atomic};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{mpsc, Mutex},
    time::Duration,
};

static OWNER: Mutex<Option<(String, u64)>> = Mutex::new(None);
static PLANNER: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);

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
    goals: Vec<Point>,
    passes: u8,
    return_to_start: bool,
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
            || self.goals.iter().chain(self.start.iter()).any(|p| {
                !(0.0..map.pano_w as f64).contains(&p.x) || !(0.0..map.pano_h as f64).contains(&p.y)
            })
        {
            return Err("InvalidRoute".into());
        }
        Ok(())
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
        Ok(())
    }
}

fn planner_command(app: &Path, islands: &Path) -> Command {
    let python =
        maapetit_maa::resolve_agent_exec_path("./python/python.exe", &app.to_string_lossy());
    let mut cmd = Command::new(python);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    // Packaged wheels have their DLLs moved out of maa/bin. Unlike an
    // agent task this module starts without the agent's bootstrap.
    let binaries = app.join("maafw");
    if binaries.is_dir() {
        cmd.env("MAAFW_BINARY_PATH", binaries);
    }
    cmd.args(["-B", "-m", "maapetit.agent.next.l4.island_route"])
        .arg(islands)
        .current_dir(app)
        .env("MAAPETIT_ROOT", app)
        .env("PYTHONUTF8", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    cmd
}

fn offline_plan(route: Itinerary) -> Result<Value, String> {
    route.check(false)?;
    let request = serde_json::to_vec(&route).map_err(|e| e.to_string())?;
    let mut child = planner_command(&get_exe_directory()?, &islands_root_dir()?)
        .spawn()
        .map_err(|e| format!("PlannerUnavailable: {e}"))?;
    let (send, recv) = mpsc::sync_channel(1);
    let out = child.stdout.take().ok_or("PlannerUnavailable")?;
    let mut input = child.stdin.take().ok_or("PlannerUnavailable")?;
    std::thread::spawn(move || {
        let mut response = Vec::new();
        let result = input.write_all(&request).and_then(|_| {
            drop(input);
            out.take(8 * 1024 * 1024 + 1).read_to_end(&mut response)
        });
        let _ = send.send(result.map(|_| response));
    });
    let result = recv.recv_timeout(Duration::from_secs(90));
    if !matches!(result, Ok(Ok(_))) {
        let _ = child.kill();
        let _ = child.wait();
        return Err("PlannerUnavailable".into());
    }
    let bytes = result
        .map_err(|_| "PlannerUnavailable")?
        .map_err(|e| e.to_string())?;
    if !child.wait().map_err(|e| e.to_string())?.success() || bytes.len() > 8 * 1024 * 1024 {
        return Err("PlannerUnavailable".into());
    }
    let response: Value = serde_json::from_slice(&bytes).map_err(|_| "PlannerUnavailable")?;
    if let Some(error) = response["error"].as_str() {
        return Err(error.to_owned());
    }
    route.check(false)?;
    Ok(response)
}

#[tauri::command]
pub async fn preview_island_route(route: Itinerary) -> Result<Value, String> {
    let permit = PLANNER.try_acquire().map_err(|_| "PlannerBusy")?;
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = permit;
        offline_plan(route)
    })
    .await
    .map_err(|e| e.to_string())?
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
    if route.goals.len() != 1 || route.start.is_some() || route.passes != 1 || route.return_to_start
    {
        return Err("InvalidRoute".into());
    }
    let path = runtime_path("minimap_nav_target.json")?;
    let _lock = OWNER.lock().map_err(|_| "StaleRequest")?;
    let seq = read_json_limited(&path)?
        .and_then(|v| v["seq"].as_u64())
        .unwrap_or_default();
    let body = serde_json::json!({
        "seq": seq.wrapping_add(1), "island_id": route.island_id, "map_revision": route.map_revision,
        "overrides_revision": route.overrides_revision, "x": route.goals[0].x, "y": route.goals[0].y,
    });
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
        ("start", _) => 1,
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
    fn planner_uses_packaged_libraries_without_changing_source_wheels() {
        let tmp = tempfile::tempdir().unwrap();
        let app = tmp.path().join("Portable Map");
        let islands = tmp.path().join("cache/islands");
        std::fs::create_dir(&app).unwrap();
        let source = planner_command(&app, &islands);
        assert!(!source.get_envs().any(|(key, _)| key == "MAAFW_BINARY_PATH"));

        let native = app.join("maafw");
        std::fs::create_dir(&native).unwrap();
        let packaged = planner_command(&app, &islands);
        assert_eq!(packaged.get_current_dir(), Some(app.as_path()));
        assert!(packaged.get_envs().any(|(key, value)| {
            key == "MAAFW_BINARY_PATH" && value == Some(native.as_os_str())
        }));
        assert_eq!(packaged.get_args().last(), Some(islands.as_os_str()));
        assert!(packaged.get_args().any(|arg| arg == "-B"));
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
