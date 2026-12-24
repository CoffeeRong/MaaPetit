//! Read-only fishing evidence for one host submission, across local journals.
use crate::bot_stats::BotStatsAccount;
use crate::ledger::Ledger::Fishing;
use crate::report_stats::{FishingReportStats, SessionStats};
use crate::sessions::fishing_run_active;
use serde_json::Value;
use std::{
    collections::{BTreeMap, BTreeSet},
    path::{Path, PathBuf},
};

/// Result of a host-side read-only fishing query (for automatic summaries or Bot queries).
pub enum FishingQueryOutcome {
    /// Aggregated facts from one or more verified sessions.
    Stats(FishingReportStats),
    /// Account scope is valid and consistent, with no matching sessions.
    Empty,
    /// Account scope or multi-account mode drifted while reading; caller should not render stale data.
    ScopeChanged,
}

/// Strictly read-only query for all fishing sessions of one account on a given 06:00 game day.
/// Never cleans, migrates, or writes any ledger file.
pub async fn query_fishing_day_readonly(
    root: PathBuf,
    account_key: String,
    bot_account: Option<BotStatsAccount>,
    game_day: String,
) -> Result<FishingQueryOutcome, String> {
    tokio::task::spawn_blocking(move || {
        read_day_stats(&root, &account_key, bot_account.as_ref(), &game_day)
    })
    .await
    .map_err(|err| err.to_string())?
}

/// Strictly read-only query for live (`running`) fishing sessions belonging to one active run.
/// Matches `meta.maa_run_id` (plus `meta.maa_task_id` when `task_ids` is non-empty); falls back
/// to `started_at >= run_started_at_ms - 5000` only for legacy sessions lacking `maa_run_id`.
pub async fn query_fishing_progress_readonly(
    root: PathBuf,
    account_key: String,
    bot_account: Option<BotStatsAccount>,
    run_id: String,
    run_started_at_ms: Option<i64>,
    task_ids: Vec<i64>,
) -> Result<FishingQueryOutcome, String> {
    tokio::task::spawn_blocking(move || {
        read_progress_stats(
            &root,
            &account_key,
            bot_account.as_ref(),
            &run_id,
            run_started_at_ms,
            &task_ids,
        )
    })
    .await
    .map_err(|err| err.to_string())?
}

fn load_verified_ledger_readonly(
    root: &Path,
    account_key: &str,
    bot_account: Option<&BotStatsAccount>,
) -> Result<Option<Value>, String> {
    let key = account_key.trim();
    let path = Fishing.path(root, key)?;
    let lock = std::fs::File::open(Fishing.dir(root).join("store.lock")).ok();
    if let Some(file) = lock.as_ref() {
        let _ = lock_shared_with_retry(file);
    }
    let raw = maapetit_storage::read_json(&path)?;
    drop(lock);
    if let Some(doc) = raw.as_ref() {
        if !Fishing.supports(doc, key) {
            return Err("钓鱼账本账号或格式不匹配。".into());
        }
    }
    let loaded = raw.is_some();
    if let Some(account) = bot_account {
        if !account.still_current(root, key, loaded)? {
            return Ok(None);
        }
    }
    Ok(Some(raw.unwrap_or_else(|| serde_json::json!({ "schema_version": 1, "days": {} }))))
}

fn aggregate_entries(entries: &[&Value], include_final_reason: bool) -> Option<FishingReportStats> {
    if entries.is_empty() {
        return None;
    }
    let mut prepared = Vec::with_capacity(entries.len());
    for entry in entries {
        let casts = entry.get("casts").and_then(Value::as_u64).unwrap_or(0);
        let catches = entry.get("catches").and_then(Value::as_u64).unwrap_or(0);
        prepared.push(((casts, catches), SessionStats::new(entry)));
    }
    let mut stats = FishingReportStats::aggregate(
        prepared.iter().map(|(counts, session)| (*counts, session)),
    )?;
    if include_final_reason {
        stats.set_final_reason(prepared.iter().map(|(_, session)| session));
    }
    Some(stats)
}

fn read_day_stats(
    root: &Path,
    account_key: &str,
    bot_account: Option<&BotStatsAccount>,
    game_day: &str,
) -> Result<FishingQueryOutcome, String> {
    let Some(doc) = load_verified_ledger_readonly(root, account_key, bot_account)? else {
        return Ok(FishingQueryOutcome::ScopeChanged);
    };
    let entries: Vec<&Value> = doc
        .get("days")
        .and_then(Value::as_object)
        .and_then(|days| days.get(game_day))
        .and_then(|day| day.get("sessions"))
        .and_then(Value::as_array)
        .map(|list| list.iter().collect())
        .unwrap_or_default();
    Ok(match aggregate_entries(&entries, false) {
        Some(stats) => FishingQueryOutcome::Stats(stats),
        None => FishingQueryOutcome::Empty,
    })
}

fn parse_started_at_ms(entry: &Value) -> Option<i64> {
    let raw = entry.get("started_at")?.as_str()?.trim();
    if raw.is_empty() {
        return None;
    }
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(raw) {
        return Some(dt.timestamp_millis());
    }
    if let Ok(naive) = chrono::NaiveDateTime::parse_from_str(raw, "%Y-%m-%dT%H:%M:%S%.f") {
        return Some(naive.and_utc().timestamp_millis());
    }
    None
}

fn belongs_to_active_run(
    entry: &Value,
    run_id: &str,
    run_started_at_ms: Option<i64>,
    task_ids: &[i64],
) -> bool {
    let meta = &entry["meta"];
    if let Some(task_id) = meta.get("maa_task_id").and_then(Value::as_i64) {
        if !task_ids.is_empty() && !task_ids.contains(&task_id) {
            return false;
        }
    }
    if let Some(owner) = meta
        .get("maa_run_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        return owner == run_id;
    }
    let Some(started_floor) = run_started_at_ms else {
        return false;
    };
    parse_started_at_ms(entry).is_some_and(|started| started >= started_floor.saturating_sub(5000))
}

fn read_progress_stats(
    root: &Path,
    account_key: &str,
    bot_account: Option<&BotStatsAccount>,
    run_id: &str,
    run_started_at_ms: Option<i64>,
    task_ids: &[i64],
) -> Result<FishingQueryOutcome, String> {
    if run_id.trim().is_empty() {
        return Ok(FishingQueryOutcome::Empty);
    }
    let Some(doc) = load_verified_ledger_readonly(root, account_key, bot_account)? else {
        return Ok(FishingQueryOutcome::ScopeChanged);
    };
    let mut entries = Vec::new();
    if let Some(days) = doc.get("days").and_then(Value::as_object) {
        for day in days.values() {
            if let Some(sessions) = day.get("sessions").and_then(Value::as_array) {
                for session in sessions {
                    if session.get("status").and_then(Value::as_str) == Some("running")
                        && belongs_to_active_run(session, run_id, run_started_at_ms, task_ids)
                    {
                        entries.push(session);
                    }
                }
            }
        }
    }
    Ok(match aggregate_entries(&entries, false) {
        Some(stats) => FishingQueryOutcome::Stats(stats),
        None => FishingQueryOutcome::Empty,
    })
}

/// Return counts only when the journal can substantiate the report's scope.
/// Progress refers to one live session; a final report needs every requested job.
pub async fn fishing_report_totals(
    root: &Path,
    run: &str,
    tasks: &[i64],
    progress_mode: Option<&'static str>,
) -> Option<(u64, u64)> {
    fishing_report_stats(root, run, tasks, progress_mode)
        .await
        .map(|stats| stats.counts())
}

/// Read and aggregate only sessions verified by the host run and task identities.
pub async fn fishing_report_stats(
    root: &Path,
    run: &str,
    tasks: &[i64],
    progress_mode: Option<&'static str>,
) -> Option<FishingReportStats> {
    let root = root.to_owned();
    let run = run.to_owned();
    let tasks = tasks.iter().copied().collect();
    let read = tokio::task::spawn_blocking(move || read_stats(&root, &run, &tasks, progress_mode));
    tokio::time::timeout(std::time::Duration::from_secs(1), read)
        .await
        .ok()?
        .ok()?
}

fn lock_shared_with_retry(lock: &std::fs::File) -> Option<()> {
    for attempt in 0..5 {
        match lock.try_lock_shared() {
            Ok(()) => return Some(()),
            Err(std::fs::TryLockError::WouldBlock) if attempt < 4 => {
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
            Err(_) => return None,
        }
    }
    None
}

fn read_stats(
    root: &Path,
    run: &str,
    tasks: &BTreeSet<i64>,
    mode: Option<&str>,
) -> Option<FishingReportStats> {
    let lock = std::fs::File::open(Fishing.dir(root).join("store.lock")).ok()?;
    lock_shared_with_retry(&lock)?;
    let mut journals = Vec::new();
    for key in Fishing.keys(root) {
        let Ok(path) = Fishing.path(root, &key) else {
            continue;
        };
        if let Ok(Some(doc)) = maapetit_storage::read_json(&path) {
            if !Fishing.matches(&key, &doc["account_key"], &doc["scope"]) {
                continue;
            }
            journals.push(doc);
        }
    }
    drop(lock);
    if mode.is_some() && !fishing_run_active(run) {
        return None;
    }
    report_stats(&journals, run, tasks, mode)
}

#[derive(Debug)]
struct Session<'a> {
    task: i64,
    mode: &'a str,
    status: &'a str,
    counts: (u64, u64),
    stats: SessionStats<'a>,
}

impl Session<'_> {
    fn agrees_with(&self, other: &Self) -> bool {
        self.task == other.task
            && self.mode == other.mode
            && self.status == other.status
            && self.counts == other.counts
    }
}

#[cfg(test)]
fn totals(
    journals: &[Value],
    run: &str,
    tasks: &BTreeSet<i64>,
    mode: Option<&str>,
) -> Option<(u64, u64)> {
    report_stats(journals, run, tasks, mode).map(|stats| stats.counts())
}

fn report_stats(
    journals: &[Value],
    run: &str,
    tasks: &BTreeSet<i64>,
    mode: Option<&str>,
) -> Option<FishingReportStats> {
    let mut sessions = BTreeMap::new();
    let mut matching_journals = BTreeSet::new();
    for (journal, doc) in journals.iter().enumerate() {
        if doc["schema_version"] != 1 {
            continue;
        }
        let Some(days) = doc.get("days").and_then(Value::as_object) else {
            continue;
        };
        for day in days.values() {
            for entry in day
                .get("sessions")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
            {
                let meta = &entry["meta"];
                let Some(task) = meta["maa_task_id"].as_i64() else {
                    continue;
                };
                if meta["maa_run_id"] != run || !tasks.contains(&task) {
                    continue;
                }
                matching_journals.insert(journal);
                let session = Session {
                    task,
                    mode: entry["mode"].as_str()?,
                    status: entry["status"].as_str()?,
                    stats: SessionStats::new(entry),
                    counts: (entry["casts"].as_u64()?, entry["catches"].as_u64()?),
                };
                let id = entry["session_id"].as_str().filter(|id| !id.is_empty())?;
                match sessions.entry(id) {
                    std::collections::btree_map::Entry::Vacant(slot) => {
                        slot.insert(session);
                    }
                    std::collections::btree_map::Entry::Occupied(mut slot) => {
                        if !slot.get().agrees_with(&session) {
                            return None;
                        }
                        slot.get_mut().stats.add_copy(entry);
                    }
                }
            }
        }
    }

    if let Some(mode) = mode {
        let mut live = sessions
            .values()
            .filter(|s| s.status == "running" && s.mode == mode);
        let found = live.next()?;
        return live
            .next()
            .is_none()
            .then(|| FishingReportStats::aggregate([(found.counts, &found.stats)]))?;
    }

    if sessions.is_empty() || sessions.values().map(|s| s.task).collect::<BTreeSet<_>>() != *tasks {
        return None;
    }
    if sessions
        .values()
        .any(|s| !matches!(s.status, "completed" | "stopped" | "interrupted" | "failed"))
    {
        return None;
    }
    let mut result = FishingReportStats::aggregate(sessions.values().map(|s| (s.counts, &s.stats)))?;
    // Migrated copies can substantiate counts, but a reason belongs to one final
    // session in one account. Never pick an owner by file order or wall time.
    if matching_journals.len() == 1 {
        result.set_final_reason(sessions.values().map(|s| &s.stats));
    }
    Some(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(run: &str, task: i64, id: &str, status: &str, casts: u64) -> Value {
        json!({
            "session_id": id, "status": status, "mode": "coastal",
            "started_at": "2026-12-15T02:00:00Z", "updated_at": "2026-12-15T02:04:00Z",
            "casts": casts, "catches": 1, "meta": {"maa_run_id": run, "maa_task_id": task},
        })
    }

    fn journal(sessions: Vec<Value>) -> Value {
        json!({"schema_version":1,"days":{"today":{"sessions":sessions}}})
    }

    #[test]
    fn report_evidence_needs_a_compatible_ledger_and_a_live_run_for_progress() {
        let root = crate::make_temp_root("report_identity");
        let tasks = BTreeSet::from([3]);
        let id = "report-owner";
        let dir = Fishing.dir(&root);
        let path = Fishing.path(&root, "CN:2").unwrap();
        std::fs::create_dir_all(dir.join("CN")).unwrap();
        std::fs::write(dir.join("store.lock"), []).unwrap();
        let active = crate::track_fishing_run(id);
        let progress = || read_stats(&root, id, &tasks, Some("coastal")).map(|s| s.counts());
        assert_eq!(progress(), None);
        let mut doc = journal(vec![row(id, 3, "own", "running", 5)]);
        for (owner, version) in [("CN:1", 1), ("CN:2", 2)] {
            doc["account_key"] = json!(owner);
            doc["schema_version"] = json!(version);
            std::fs::write(&path, doc.to_string()).unwrap();
            assert_eq!(progress(), None);
        }
        // An unrelated, misplaced copy must not hide the valid ledger either.
        let mut foreign = journal(vec![row(id, 3, "foreign", "running", 77)]);
        foreign["account_key"] = json!("CN:1");
        std::fs::write(Fishing.path(&root, "CN:3").unwrap(), foreign.to_string()).unwrap();
        doc["schema_version"] = json!(1);
        std::fs::write(&path, doc.to_string()).unwrap();
        assert_eq!(progress(), Some((5, 1)));
        drop(active);
        assert_eq!(progress(), None);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), doc.to_string());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn progress_uses_native_job_within_run_even_after_observer_restarts() {
        let mut legacy = row("run", 7, "legacy", "running", 50);
        legacy["meta"].as_object_mut().unwrap().remove("maa_run_id");
        let other_journal = journal(vec![
            row("other-instance", 7, "simultaneous", "running", 99),
            legacy,
        ]);
        let live = row("run", 7, "live", "running", 3);
        let journals = [
            other_journal,
            journal(vec![
                row("run", 8, "same-queue-retry", "running", 51),
                row("previous-run", 7, "earlier", "running", 52),
                live.clone(),
            ]),
            journal(vec![live]),
        ];
        let tasks = BTreeSet::from([7]);
        assert_eq!(
            totals(&journals, "run", &tasks, Some("coastal")),
            Some((3, 1))
        );
        assert_eq!(totals(&journals, "run", &tasks, Some("inland_lake")), None);
        assert_eq!(totals(&journals, "unknown", &tasks, Some("coastal")), None);
    }

    #[test]
    fn final_sums_owned_segments_once_and_omits_incomplete_totals() {
        let first = row("run", 7, "day-one", "completed", 3);
        let journals = [
            journal(vec![
                first.clone(),
                row("run", 7, "day-two", "stopped", 4),
                row("next-run", 7, "next", "completed", 90),
                row("run", 8, "second-job", "completed", 2),
                row("run", 99, "unrequested", "completed", 50),
            ]),
            journal(vec![first]),
        ];
        assert_eq!(
            totals(&journals, "run", &BTreeSet::from([7, 8]), None),
            Some((9, 3))
        );
        assert_eq!(
            totals(&journals, "run", &BTreeSet::from([7, 8, 9]), None),
            None
        );

        let mut conflicting = journals.to_vec();
        conflicting.push(journal(vec![row("run", 7, "day-one", "completed", 99)]));
        assert_eq!(
            totals(&conflicting, "run", &BTreeSet::from([7, 8]), None),
            None
        );
        let mut unfinished = journals.to_vec();
        unfinished.push(journal(vec![row("run", 7, "unfinished", "running", 1)]));
        assert_eq!(
            totals(&unfinished, "run", &BTreeSet::from([7, 8]), None),
            None
        );
    }

    #[test]
    fn cross_day_segments_are_counted_once_with_optional_field_coverage() {
        use crate::FishingMetric;
        let mut first = row("run", 7, "before-midnight", "completed", 3);
        first["escaped"] = json!(0);
        let mut second = row("run", 7, "after-midnight", "stopped", 4);
        second["timeouts"] = json!(2);
        let journals = [
            json!({
                "schema_version":1,"days":{
                    "2026-12-15":{"sessions":[first]},
                    "2026-12-16":{"sessions":[second]}
                }
            }),
            journal(vec![first]),
        ];
        let stats = report_stats(&journals, "run", &BTreeSet::from([7]), None).unwrap();
        assert_eq!(stats.counts(), (7, 2));
        assert_eq!(stats.sessions(), 2);
        assert_eq!(stats.metric(FishingMetric::Escaped), Some((0, 1)));
        assert_eq!(stats.metric(FishingMetric::Timeouts), Some((2, 1)));
    }

    #[test]
    fn only_a_settled_session_in_one_matching_journal_supplies_the_final_reason() {
        use crate::FishingStop;
        let mut early = row("run", 7, "a", "completed", 3);
        early["ended_at"] = json!("2026-12-15T02:03:00Z");
        early["stop_reason"] = json!("体力耗尽");
        let mut late = row("run", 7, "b", "completed", 4);
        late["ended_at"] = json!("2026-12-15T02:05:00Z");
        late["reason_code"] = json!("catch_limit");
        late["reason_value"] = json!(1);
        late["stop_reason"] = json!("private local diagnostic");
        let read = |journals: &[Value]| {
            report_stats(journals, "run", &BTreeSet::from([7]), None).unwrap()
        };
        let mut unrelated = early.clone();
        unrelated["meta"]["maa_run_id"] = json!("other-run");
        unrelated["ended_at"] = json!("2026-12-15T02:06:00Z");
        let owned = read(&[
            journal(vec![late.clone(), early.clone()]),
            journal(vec![unrelated]),
        ]);
        assert!(matches!(owned.stop(), Some(FishingStop::CatchLimit { count }) if count.get() == 1));
        let split = read(&[journal(vec![early.clone()]), journal(vec![late.clone()])]);
        assert_eq!(split.counts(), (7, 2));
        assert!(split.stop().is_none());
        late["status"] = json!("interrupted");
        assert!(read(&[journal(vec![early.clone(), late.clone()])]).stop().is_none());
        late["status"] = json!("completed");
        late.as_object_mut().unwrap().remove("reason_code");
        late["stop_reason"] = json!("手动停止");
        assert!(read(&[journal(vec![early, late])]).stop().is_none());
    }

    #[test]
    fn two_running_sessions_for_the_same_task_are_ambiguous() {
        let journals = [journal(vec![
            row("run", 7, "one", "running", 3),
            row("run", 7, "two", "running", 4),
        ])];
        assert!(report_stats(&journals, "run", &BTreeSet::from([7]), Some("coastal")).is_none());
    }

    #[test]
    fn conflicting_detail_does_not_discard_consistent_counts_or_other_fields() {
        use crate::FishingMetric;
        let mut first = row("run", 7, "one", "completed", 3);
        first["escaped"] = json!(2);
        first["timeouts"] = json!(0);
        let mut duplicate = first.clone();
        duplicate["escaped"] = json!(4);
        let journals = [journal(vec![first]), journal(vec![duplicate])];
        let stats = report_stats(&journals, "run", &BTreeSet::from([7]), None).unwrap();
        assert_eq!(
            totals(&journals, "run", &BTreeSet::from([7]), None),
            Some((3, 1))
        );
        assert_eq!(stats.metric(FishingMetric::Escaped), None);
        assert_eq!(stats.metric(FishingMetric::Timeouts), Some((0, 1)));
    }

    #[test]
    fn malformed_sibling_journal_does_not_abort_valid_journal() {
        let malformed = json!({"schema_version": 1, "days": "corrupted"});
        let valid = journal(vec![row("run", 7, "ok", "completed", 6)]);
        let stats = report_stats(&[malformed, valid], "run", &BTreeSet::from([7]), None).unwrap();
        assert_eq!(stats.counts(), (6, 1));
    }

    #[test]
    fn readonly_day_and_progress_queries_filter_scope_without_writes() {
        let root = crate::make_temp_root("readonly_query");
        let dir = Fishing.dir(&root);
        std::fs::create_dir_all(dir.join("CN")).unwrap();
        std::fs::write(dir.join("store.lock"), []).unwrap();
        let key = "CN:100000001";
        let path = Fishing.path(&root, key).unwrap();
        let mut legacy_running = row("", 9, "legacy-live", "running", 4);
        legacy_running["meta"].as_object_mut().unwrap().remove("maa_run_id");
        legacy_running["started_at"] = json!("2026-12-24T10:00:00Z");
        let doc = json!({
            "schema_version": 1,
            "scope": "fishing_stats",
            "account_key": key,
            "days": {
                "2026-12-23": { "sessions": [row("old", 1, "prev-day", "completed", 99)] },
                "2026-12-24": {
                    "sessions": [
                        row("run-1", 7, "done", "completed", 10),
                        row("run-1", 8, "live", "running", 5),
                        row("other-run", 8, "other-live", "running", 50),
                        legacy_running,
                    ]
                }
            }
        });
        let raw = doc.to_string();
        std::fs::write(&path, &raw).unwrap();

        let day = read_day_stats(&root, key, None, "2026-12-24").unwrap();
        let FishingQueryOutcome::Stats(day_stats) = day else {
            panic!("expected day stats");
        };
        assert_eq!(day_stats.sessions(), 4);
        assert_eq!(day_stats.counts(), (69, 4));

        // Progress scoped to run-1 + task 8 matches only its running session.
        let progress = read_progress_stats(&root, key, None, "run-1", None, &[8]).unwrap();
        let FishingQueryOutcome::Stats(progress_stats) = progress else {
            panic!("expected progress stats");
        };
        assert_eq!(progress_stats.sessions(), 1);
        assert_eq!(progress_stats.counts(), (5, 1));

        // Legacy fallback without maa_run_id honors run_started_at_ms boundary.
        let floor_ms = chrono::DateTime::parse_from_rfc3339("2026-12-24T10:00:02Z")
            .unwrap()
            .timestamp_millis();
        let legacy = read_progress_stats(&root, key, None, "legacy-run", Some(floor_ms), &[9])
            .unwrap();
        let FishingQueryOutcome::Stats(legacy_stats) = legacy else {
            panic!("expected legacy progress stats");
        };
        assert_eq!(legacy_stats.counts(), (4, 1));

        // Ledger file remains completely untouched (strictly read-only).
        assert_eq!(std::fs::read_to_string(&path).unwrap(), raw);
        std::fs::remove_dir_all(root).unwrap();
    }
}
