//! One offline planner process at a time for the map and patrol pages.
use super::islands_root_dir;
use maapetit_storage::get_exe_directory;
use serde_json::Value;
use std::{
    io::{Read, Write},
    path::Path,
    process::{Command, Stdio},
    sync::mpsc,
    time::Duration,
};

static PLANNER: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);

#[derive(Clone, Copy)]
pub(super) enum Planner {
    Navigation,
    Scan,
    Patrol,
}

fn planner_command(app: &Path, islands: &Path, engine: Planner) -> Command {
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
    let module = match engine {
        Planner::Scan => "maapetit.agent.action.island_workspace",
        Planner::Navigation => "maapetit.agent.next.l4.island_route",
        Planner::Patrol => "maapetit.agent.next.l4.patrol.plan",
    };
    cmd.args(["-B", "-m", module])
        .arg(islands)
        .current_dir(app)
        .env("MAAPETIT_ROOT", app)
        .env("PYTHONUTF8", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    cmd
}

fn execute(request: Vec<u8>, engine: Planner) -> Result<Value, String> {
    let mut child = planner_command(&get_exe_directory()?, &islands_root_dir()?, engine)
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
    Ok(response)
}

/// Settings and offline scan review share the planner semaphore. Python
/// resolves opaque history and cache IDs. No filesystem path comes from the UI.
#[tauri::command]
pub async fn island_scan_workspace(mut request: Value) -> Result<Value, String> {
    match request["action"].as_str() {
        Some("nameplate" | "cacheAccess" | "treeHistory" | "redetectTrees" | "terrain") => {
            Planner::Scan.run(&request).await
        }
        Some("list" | "save" | "register") => {
            request["screen"] = serde_json::json!(crate::commands::overlay::game_client_size());
            Planner::Scan.run(&request).await
        }
        _ => Err("InvalidScan".into()),
    }
}

impl Planner {
    pub(super) async fn run(self, request: &impl serde::Serialize) -> Result<Value, String> {
        let bytes = serde_json::to_vec(request).map_err(|e| e.to_string())?;
        if bytes.len() > 65536 {
            return Err("InvalidRoute".into());
        }
        let permit = PLANNER.try_acquire().map_err(|_| "PlannerBusy")?;
        tauri::async_runtime::spawn_blocking(move || {
            let _guard = permit;
            execute(bytes, self)
        })
        .await
        .map_err(|e| e.to_string())?
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn planner_uses_packaged_libraries_without_changing_source_wheels() {
        let tmp = tempfile::tempdir().unwrap();
        let app = tmp.path().join("Portable Map");
        let islands = tmp.path().join("cache/islands");
        std::fs::create_dir(&app).unwrap();
        let source = planner_command(&app, &islands, Planner::Navigation);
        assert!(!source.get_envs().any(|(key, _)| key == "MAAFW_BINARY_PATH"));

        let native = app.join("maafw");
        std::fs::create_dir(&native).unwrap();
        let packaged = planner_command(&app, &islands, Planner::Patrol);
        assert!(packaged
            .get_args()
            .any(|arg| arg == "maapetit.agent.next.l4.patrol.plan"));
        assert_eq!(packaged.get_current_dir(), Some(app.as_path()));
        assert!(packaged.get_envs().any(|(key, value)| {
            key == "MAAFW_BINARY_PATH" && value == Some(native.as_os_str())
        }));
        assert_eq!(packaged.get_args().last(), Some(islands.as_os_str()));
        assert!(packaged.get_args().any(|arg| arg == "-B"));
    }
}
