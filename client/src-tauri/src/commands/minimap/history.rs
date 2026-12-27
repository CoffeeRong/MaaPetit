//! Read-only replay access, confined to completed runs for the displayed map revision.
use super::{catalog::check_revision, read_json_limited, resolve_island_dir};
use maapetit_storage::get_app_data_dir;
use serde_json::{json, Value};
use std::path::Path;

fn run_file(dir: &Path, name: &str) -> Option<Value> {
    let file = dir.join(name);
    if file.is_symlink() || !file.is_file() {
        return None;
    }
    read_json_limited(&file).ok().flatten()
}

fn selected_runs(root: &Path, island: &str, revision: &str, selected: Option<&str>) -> Vec<Value> {
    let mut runs = Vec::new();
    let Ok(entries) = root.read_dir() else {
        return runs;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if !entry.file_type().is_ok_and(|t| t.is_dir()) || path.is_symlink() {
            continue;
        }
        let Ok(id) = entry.file_name().into_string() else {
            continue;
        };
        if selected.is_some_and(|req| req != id)
            || !id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        {
            continue;
        }
        let Some(meta) = run_file(&path, "manifest.json") else {
            continue;
        };
        if meta["runId"] != id || meta["mapId"] != island || meta["mapRevision"] != revision {
            continue;
        }
        let Some(summary) = run_file(&path, "summary.json") else {
            continue;
        };
        if summary["runId"] != id
            || !summary["elapsedMs"].is_u64()
            || !path.join("replay.json").is_file()
        {
            continue;
        }
        if selected.is_some() {
            if let Some(replay) = run_file(&path, "replay.json") {
                runs.push(replay);
            }
            break;
        }
        runs.push(json!({
            "id":id, "started":meta["startedUtc"], "mode":meta["mode"],
            "outcome":summary["outcome"], "reason":summary["failureCode"],
            "elapsedMs":summary["elapsedMs"], "errorCells":summary["arrivalErrorCells"],
            "opens":summary["mapOpens"], "collisions":summary["recoveryCount"],
            "turns":summary["turnCount"], "mapMs":summary["mapObservationMs"],
            "replans":summary["replanCount"], "done":summary["completedGoals"]
        }));
    }
    runs.sort_by(|a, b| b["started"].as_str().cmp(&a["started"].as_str()));
    runs.truncate(15);
    runs
}

#[tauri::command]
pub async fn island_navigation_history(
    island_id: String,
    map_revision: String,
    run_id: Option<String>,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let dir = resolve_island_dir(&island_id)?;
        check_revision(&dir, &map_revision)?;
        let root = get_app_data_dir()?.join("cache/navigation/runs");
        let mut rows = selected_runs(&root, &island_id, &map_revision, run_id.as_deref());
        check_revision(&dir, &map_revision)?;
        if run_id.is_some() {
            rows.pop().ok_or_else(|| "ReplayUnavailable".to_owned())
        } else {
            Ok(Value::Array(rows))
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn replay_reads_only_matching_finished_runs_and_omits_local_paths() {
        let tmp = tempfile::tempdir().unwrap();
        for (id, island, rev) in [
            ("current", "A", "v1"),
            ("old", "A", "v0"),
            ("other", "B", "v1"),
            ("partial", "A", "v1"),
        ] {
            let dir = tmp.path().join(id);
            fs::create_dir(&dir).unwrap();
            fs::write(
                dir.join("manifest.json"),
                json!({"runId":id,"mapId":island,"mapRevision":rev,"startedUtc":"2026-01-01"})
                    .to_string(),
            )
            .unwrap();
            fs::write(dir.join("replay.json"), r#"{"positions":[],"events":[]}"#).unwrap();
            if id != "partial" {
                fs::write(
                    dir.join("summary.json"),
                    json!({"runId":id,"elapsedMs":15,"evidenceDir":"private"}).to_string(),
                )
                .unwrap();
            }
        }
        let all = selected_runs(tmp.path(), "A", "v1", None);
        assert_eq!(all.len(), 1);
        assert_eq!(all[0]["id"], "current");
        assert!(all[0].get("evidenceDir").is_none());
        for bad in ["other", "old", "../current", "partial"] {
            assert!(selected_runs(tmp.path(), "A", "v1", Some(bad)).is_empty());
        }
        assert_eq!(
            selected_runs(tmp.path(), "A", "v1", Some("current"))[0]["events"],
            json!([])
        );
    }
}
