//! Ownership and shutdown of a single SDK client and its child.
use maapetit_hdr::BoundAgentClient;
use std::{
    thread,
    time::{Duration, Instant},
};

/// Every spawned process has an owner, even during a failed or cancelled handshake.
pub(crate) struct Process {
    child: std::process::Child,
    #[cfg(windows)]
    tree: Option<std::os::windows::io::OwnedHandle>,
}

impl Process {
    pub(crate) fn attach(
        mut child: std::process::Child,
    ) -> (
        Self,
        Option<std::process::ChildStdout>,
        Option<std::process::ChildStderr>,
    ) {
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let process = Self {
            #[cfg(windows)]
            tree: crate::commands::maa_agent::agent_process_job(&child),
            child,
        };
        (process, stdout, stderr)
    }

    pub(crate) fn status(&mut self) -> std::io::Result<Option<std::process::ExitStatus>> {
        self.child.try_wait()
    }

    /// Terminate the child process immediately without detaching its SDK client.
    /// Used on forced-stop timeouts so the IPC peer closes and `MaaTasker` unwinds
    /// before `AgentClient::disconnect` / `Destroy` runs.
    pub(crate) fn kill_now(&mut self) {
        // Close even when the parent has already crashed or been reaped.
        #[cfg(windows)]
        drop(self.tree.take());
        if !matches!(self.status(), Ok(Some(_))) {
            let _ = self.child.kill();
        }
    }

    /// Native connect blocks. Keep a cancellation path to the child before it can
    /// be published in the instance, without calling SDK methods concurrently.
    pub(crate) fn handshake<T>(
        &mut self,
        stop: &crate::StopSignal,
        connect: impl FnOnce() -> T,
    ) -> T {
        thread::scope(|scope| {
            let (done, receiver) = std::sync::mpsc::channel::<()>();
            scope.spawn(move || {
                while let Err(std::sync::mpsc::RecvTimeoutError::Timeout) =
                    receiver.recv_timeout(Duration::from_millis(100))
                {
                    if stop.requested() {
                        self.kill_now();
                        break;
                    }
                }
            });
            let result = connect();
            drop(done);
            result
        })
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        self.kill_now();
        let _ = self.child.wait();
    }
}

struct Client(BoundAgentClient);

impl Drop for Client {
    fn drop(&mut self) {
        let _ = self.0.disconnect();
    }
}

/// Drop the SDK client before its process, including on partial startup failure.
pub(crate) struct Agent {
    client: Client,
    process: Process,
}

impl Agent {
    pub(crate) fn new(client: BoundAgentClient, process: Process) -> Self {
        Self {
            client: Client(client),
            process,
        }
    }

    pub(crate) fn kill_process(&mut self) {
        self.process.kill_now();
    }

    /// Shrink the SDK timeout before disconnecting when the child has already
    /// exited or been force-killed, avoiding a 60s wait on a dead IPC peer.
    pub(crate) fn shrink_timeout_if_dead(&mut self) {
        if matches!(self.process.status(), Ok(Some(_))) {
            let _ = self.client.0.set_timeout(1_000);
        }
    }

    fn disconnect(mut self) -> Process {
        self.shrink_timeout_if_dead();
        drop(self.client);
        self.process
    }
}

/// All children share one grace period and participate in the host shutdown drain.
pub(crate) fn disconnect_agents(runs: &tokio_util::task::TaskTracker, agents: Vec<Agent>) {
    if agents.is_empty() {
        return;
    }
    let pending = runs.token();
    let mut children: Vec<_> = agents.into_iter().map(Agent::disconnect).collect();
    thread::spawn(move || {
        let _pending = pending;
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            children.retain_mut(|child| matches!(child.status(), Ok(None)));
            if children.is_empty() {
                return;
            }
            thread::sleep(Duration::from_millis(100));
        }
        drop(children);
    });
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use std::io::{BufRead, BufReader, Write};
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    #[test]
    fn shutdown_releases_inherited_agent_log_pipes() {
        for shutdown in ["handshake", "force", "drop", "parent-exited"] {
            let mut child = Command::new("cmd.exe")
                .args(["/d", "/q"])
                .creation_flags(0x0800_0000)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .spawn()
                .unwrap();
            // Hold stdin through shutdown so EOF cannot end the grandchild for us.
            let mut input = child.stdin.take().unwrap();
            let (mut process, stdout, stderr) = Process::attach(child);
            let (tx, rx) = std::sync::mpsc::channel();
            let err_tx = tx.clone();
            thread::spawn(move || {
                std::io::copy(&mut stderr.unwrap(), &mut std::io::sink()).unwrap();
                let _ = err_tx.send("stderr");
            });
            thread::spawn(move || {
                for line in BufReader::new(stdout.unwrap()).lines() {
                    if line.unwrap().ends_with("worker-ready") {
                        let _ = tx.send("ready");
                    }
                }
                let _ = tx.send("stdout");
            });
            // Start the worker only once the agent has been assigned to both jobs.
            input
                .write_all(b"cmd /d /q /c \"echo worker-ready&set /p line=\"\r\n")
                .unwrap();
            let receive = || rx.recv_timeout(Duration::from_secs(5)).expect(shutdown);
            assert_eq!(receive(), "ready");
            let drained = || {
                let mut pipes = [receive(), receive()];
                pipes.sort();
                assert_eq!(pipes, ["stderr", "stdout"]);
            };
            match shutdown {
                "handshake" => {
                    let stop = crate::StopSignal::default();
                    stop.set(crate::StopReason::User);
                    process.handshake(&stop, drained);
                }
                "force" => {
                    process.kill_now();
                    drained();
                }
                _ => {
                    if shutdown == "parent-exited" {
                        process.child.kill().unwrap();
                        process.child.wait().unwrap();
                    }
                    drop(process);
                    drained();
                }
            }
        }
    }
}
