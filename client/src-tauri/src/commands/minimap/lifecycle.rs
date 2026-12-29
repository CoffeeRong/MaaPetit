//! Ownership of automatic surfaces is independent of visibility or capture protection.
use serde_json::Value;
use std::collections::VecDeque;
use std::time::SystemTime;

use super::scan_deadline;

#[derive(Debug, Default)]
pub(super) struct TaskUpdates {
    current: Option<String>,
    retired: VecDeque<String>,
    updated: u64,
    ended: bool,
    pending: Option<(SystemTime, Value)>,
}

pub(super) fn task_id(state: &Value) -> Option<&str> {
    state["scan"]["id"]
        .as_str()
        .or_else(|| state["gps"]["run_id"].as_str())
        .filter(|id| !id.is_empty())
}

impl TaskUpdates {
    /// Keep the expiry of a scan even if a different task overwrites the file
    /// or the writer disappears. Navigation snapshots need no timer or copy.
    pub(super) fn poll(
        &mut self, incoming: Option<Value>, now: SystemTime,
    ) -> (Option<Value>, Option<SystemTime>) {
        if let Some(mut value) = incoming {
            let deadline = scan_deadline(&mut value, now);
            if self.accept(&value) {
                self.pending = deadline.map(|until| (until, value.clone()));
                return (Some(value), deadline);
            }
        }
        if let Some((until, _)) = &self.pending {
            if now < *until {
                return (None, Some(*until));
            }
        }
        if let Some((_, mut value)) = self.pending.take() {
            scan_deadline(&mut value, now);
            if self.accept(&value) {
                return (Some(value), None);
            }
        }
        (None, None)
    }

    pub(super) fn accept(&mut self, state: &Value) -> bool {
        let active = state["active"] == true;
        let id = task_id(state);
        let updated = state["updated_at_ms"].as_u64().unwrap_or_default();
        if updated < self.updated {
            return false;
        }
        if id != self.current.as_deref() {
            if id.is_some_and(|value| self.retired.iter().any(|old| old == value)) {
                return false;
            }
            if !active && self.current.is_some() && !self.ended {
                return false;
            }
            if let Some(old) = self.current.take() {
                // Bound the guard for out-of-order delivery to the retained task history.
                if self.retired.len() == 15 {
                    self.retired.pop_front();
                }
                self.retired.push_back(old);
            }
            self.current = id.map(str::to_owned);
        } else if self.ended && active && id.is_some() {
            return false;
        }
        self.updated = updated;
        self.ended = !active;
        true
    }
}
