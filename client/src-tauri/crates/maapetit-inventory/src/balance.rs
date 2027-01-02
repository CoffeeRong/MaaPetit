//! Replacements establish a balance. Deltas (consuming, giving, undoing) never move it.
//! All callers compare the original action interval with the same per-level markers.
use std::collections::BTreeMap;
use std::sync::{Mutex, PoisonError};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use super::number::Touched;
use crate::materials::{valid_material_id, MAX_MATERIALS};

pub(super) const MAX_STARS: usize = 3;
pub(super) type Calibrations = BTreeMap<String, [u64; MAX_STARS]>;

/// Now, in UTC microseconds, and never the same twice in one process: what was read first and used then has to be told apart.
/// The host and the agent compare their times with each other, so both take them from here. The clock that Python has on Windows
/// stands still for 15 ms at a time.
pub(super) fn now_us() -> u64 {
    static TOLD: Mutex<u64> = Mutex::new(0);
    let mut told = TOLD.lock().unwrap_or_else(PoisonError::into_inner);
    *told = (*told + 1).max(chrono::Utc::now().timestamp_micros().max(0) as u64);
    *told
}

/// When a scan was over. `at` says that in seconds: for one that has just ended it is this very second, and now is nearer to it. One that no
/// host was there to take in was over long ago, and says nothing of what was used since.
pub(super) fn over_us(at: &str) -> u64 {
    let now = now_us();
    let told = chrono::DateTime::parse_from_rfc3339(at).map_or(now, |at| at.timestamp_micros().max(0) as u64);
    if now.saturating_sub(told) < 1_000_000 { now } else { told }
}

/// Tab items have one level. Ingredient markers stay in the ingredient section for the agent.
#[derive(Default, Deserialize, Serialize)]
pub(super) struct Balances {
    #[serde(default)]
    pub calibrated_us: Calibrations,
    /// A late count must not undo a newer delta. Another independent debit still applies.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub adjusted_us: Calibrations,
    /// A clean, complete tab also establishes zero for unlisted items. Keep one
    /// timestamp instead of writing the entire furniture catalog into the save.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub whole_us: BTreeMap<String, u64>,
    /// Runs of one source are serial. Keep one cursor per source, independent of later scans.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub applied: BTreeMap<String, Cursor>,
    /// What a later version has put there. It stays in the file.
    #[serde(flatten)]
    left: Map<String, Value>,
}

impl Balances {
    pub fn parse(value: &Value) -> Option<Self> {
        let saved: Self = serde_json::from_value(value.clone()).ok()?;
        for table in [&saved.calibrated_us, &saved.adjusted_us] {
            if table.len() > MAX_MATERIALS || !table.keys().all(|id| valid_material_id(id)) {
                return None;
            }
        }
        if !saved.whole_us.keys().all(|name| crate::materials::tabs().any(|tab| tab == name)) {
            return None;
        }
        Some(saved)
    }
}

#[derive(Default, Deserialize, Serialize)]
pub(super) struct Cursor {
    pub session: String,
    pub batches: usize,
    pub end_us: u64,
    pub review: bool,
    /// As in `Balances`.
    #[serde(flatten)]
    left: Map<String, Value>,
}

impl Cursor {
    pub fn new(session: &str, batches: usize, end_us: u64, review: bool) -> Self {
        Self { session: session.into(), batches, end_us, review, ..Self::default() }
    }
}

pub(super) fn calibrate(table: &mut Calibrations, replaced: Touched, at_us: u64) {
    for (id, levels) in replaced {
        for level in levels.into_iter().filter(|level| *level < MAX_STARS) {
            let marks = table.entry(id.clone()).or_default();
            marks[level] = marks[level].max(at_us);
        }
    }
}

#[derive(Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Order {
    Apply,
    Covered,
    Review,
}

/// Only an operation strictly on one side of every possible level is unambiguous.
pub(super) fn decide(
    balances: &Calibrations,
    adjustments: Option<&Calibrations>,
    id: &str,
    levels: std::ops::Range<usize>,
    start: u64,
    end: u64,
    cached: bool,
) -> Order {
    if start == 0 || start > end || levels.is_empty() || levels.end > MAX_STARS {
        return Order::Review;
    }
    let replaced = balances.get(id).copied().unwrap_or_default();
    let adjusted = adjustments.and_then(|rows| rows.get(id)).copied().unwrap_or_default();
    order(levels.map(|i| replaced[i].max(adjusted[i])), start, end, cached)
}

fn order(mut marks: impl Iterator<Item = u64> + Clone, start: u64, end: u64, cached: bool) -> Order {
    if marks.clone().all(|mark| mark < start || (cached && mark == end)) {
        Order::Apply
    } else if marks.all(|mark| mark > end) {
        Order::Covered
    } else {
        Order::Review
    }
}

impl Balances {
    pub fn addition(&self, id: &str, tab: &str, start: u64, end: u64) -> Order {
        let item = self.calibrated_us.get(id).map_or(0, |marks| marks[0]);
        let whole = self.whole_us.get(tab).copied().unwrap_or_default();
        order(std::iter::once(item.max(whole)), start, end, false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn no_two_moments_are_the_same_whoever_asks() {
        let ask = || (0..2_000).map(|_| now_us()).collect::<Vec<_>>();
        let others: Vec<_> = (0..4).map(|_| std::thread::spawn(ask)).collect();
        let mine = ask();
        assert!(mine.windows(2).all(|pair| pair[0] < pair[1]));
        let mut all: Vec<_> = others.into_iter().flat_map(|other| other.join().unwrap()).chain(mine).collect();
        let asked = all.len();
        all.sort_unstable();
        all.dedup();
        assert_eq!(all.len(), asked);
    }

    #[test]
    fn what_a_later_version_has_put_there_stays() {
        let cursor = json!({ "session": "s", "batches": 1, "end_us": 5, "review": false, "steps": [1, 2] });
        let saved = json!({ "calibrated_us": { "41002": [1, 0, 0] }, "applied": { "cooking": cursor }, "later": { "craft": 3 } });
        assert_eq!(json!(Balances::parse(&saved).unwrap()), saved);
        assert!(Balances::parse(&json!({ "adjusted_us": { "41002": [1] } })).is_none());
    }

    #[test]
    fn a_scan_is_as_old_as_its_look() {
        let before = now_us();
        assert!(over_us(&chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true)) > before, "it has just ended");
        assert!(over_us("no time") > before);
        assert_eq!(over_us("2026-12-25T00:00:01Z"), 1_798_156_801_000_000, "nobody was there to take it in");
    }
}
