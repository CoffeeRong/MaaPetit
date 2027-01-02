//! Permanent footprints. A scan observes a counter, a claim button or a completion
//! stamp. Only this module interprets those observations against the shared catalog.
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::sync::LazyLock;

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

pub(super) use super::account_files::FOOTPRINTS as FILES;
use super::account_files::LockedFiles;
use super::entries::{as_it_stands, Entries, Form, Part};
use super::reading::{Found, Kept, NotKept, BAD_REPORT};

#[derive(Deserialize)]
struct Reward {
    target: u64,
    footprints: u64,
    luca: u64,
}

#[derive(Deserialize)]
struct Goal {
    key: String,
    group_no: u8,
    visibility: String,
    tiers: Vec<Reward>,
}

static GOALS: LazyLock<BTreeMap<String, Goal>> = LazyLock::new(|| {
    #[derive(Deserialize)]
    struct Catalog { achievements: Vec<Goal> }
    let catalog: Catalog = serde_json::from_str(include_str!("../../../../../resource/data/footprints.json"))
        .expect("permanent footprints");
    catalog.achievements.into_iter().map(|goal| (goal.key.clone(), goal)).collect()
});

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Report {
    cards: Vec<Card>,
    groups: BTreeMap<u8, (usize, usize)>,
    whole: bool,
    unclear: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Card {
    key: String,
    current: Option<u64>,
    target: Option<u64>,
    stamp: Option<String>,
    #[serde(default)]
    ready: bool,
    points: Option<u64>,
    luca: Option<u64>,
    lit: Option<usize>,
}

#[derive(Serialize, Deserialize, PartialEq, Debug)]
#[serde(rename_all = "snake_case")]
enum State { Progress, Ready, Stamped }

#[derive(Serialize, Deserialize, Debug)]
struct Progress {
    state: State,
    /// Number of stages cleared before the active one. Not derived from current inventory.
    cleared: usize,
    stage: Option<usize>,
    current: Option<u64>,
    stamp: Option<String>,
    at: String,
}

#[derive(Serialize, Deserialize)]
struct Summary {
    at: String,
    last_full: Option<String>,
    whole: bool,
    groups: BTreeMap<u8, (usize, usize)>,
    seen: BTreeSet<String>,
    unclear: BTreeSet<String>,
}

fn date(text: &str) -> bool {
    text.len() == 10 && chrono::NaiveDate::parse_from_str(text, "%Y-%m-%d").is_ok()
}

fn read_card(path: &[&str], value: &Value) -> Option<Value> {
    let goal = GOALS.get(path[0])?;
    let p: Progress = serde_json::from_value(value.clone()).ok()?;
    let valid = match p.state {
        State::Stamped => p.cleared == goal.tiers.len() && p.stamp.as_deref().is_some_and(date),
        State::Ready => p.cleared < goal.tiers.len() && p.stage.is_none_or(|n| n == p.cleared + 1),
        State::Progress => p.stage == Some(p.cleared + 1) && p.current? < goal.tiers.get(p.cleared)?.target,
    };
    valid.then(|| value.clone())
}

fn read_summary(_: &[&str], value: &Value) -> Option<Value> {
    if value.is_null() { return Some(Value::Null); }
    serde_json::from_value::<Summary>(value.clone()).ok().map(|_| value.clone())
}

const CARDS: Part = Part { name: "cards", depth: 1, read: read_card };
fn read_sort(_: &[&str], value: &Value) -> Option<Value> {
    if value.is_null() { return Some(Value::Null); }
    matches!(value.as_str()?, "ratio" | "gap" | "luca").then(|| value.clone())
}

const SORT: Part = Part { name: "sort", depth: 0, read: read_sort };
const SCAN: Part = Part { name: "scan", depth: 0, read: read_summary };
pub(super) const FORM: Form = Form {
    version: 1, parts: &[CARDS, SCAN, SORT], whole: false, from_earlier: |file| file, told: as_it_stands,
};

/// Only the ranking preference is editable. Scanning never changes it.
pub(super) fn update(locked: &LockedFiles, key: &str, entries: &mut Entries, changes: &Map<String, Value>) -> Result<(), String> {
    if changes.keys().any(|k| k != SORT.name) {
        return Err("常驻足迹进度只通过扫描更新。".into());
    }
    if let Some(value) = changes.get(SORT.name) {
        entries.set(&[SORT.name], Some(read_sort(&[], value).ok_or("足迹排序方式无效。")?));
    }
    FILES.save(locked, key, &entries.file(&FORM, &super::account_files::now()))
}

impl Card {
    fn resolve(&self, goal: &Goal, old: Option<&Progress>, at: &str) -> Option<Progress> {
        let cleared = old.map_or(0, |p| p.cleared);
        let mut p = Progress { state: State::Progress, cleared, stage: None, current: None, stamp: None, at: at.into() };
        if let Some(day) = &self.stamp {
            if !date(day) || self.ready || self.current.is_some() || self.target.is_some() {
                return None;
            }
            p.state = State::Stamped;
            p.stamp = Some(day.clone());
            p.cleared = goal.tiers.len();
            return Some(p);
        }
        if cleared == goal.tiers.len() {
            return None;
        }
        if self.ready {
            if self.current.is_some() || self.target.is_some() {
                return None;
            }
            p.state = State::Ready;
        } else if self.current? >= self.target? {
            return None;
        }
        let mut options = goal.tiers.iter().enumerate().filter(|(i, reward)| {
            self.target.is_none_or(|n| n == reward.target) && self.lit.is_none_or(|n| n == *i)
                && self.points.is_none_or(|n| n == reward.footprints) && self.luca.is_none_or(|n| n == reward.luca)
        });
        let (index, _) = options.next()?;
        if options.next().is_some() {
            return self.ready.then_some(p); // a button alone never establishes a counter
        }
        if index < cleared {
            return None;
        }
        p.cleared = index;
        p.stage = Some(index + 1);
        p.current = self.current;
        Some(p)
    }
}

fn merge(report: Report, entries: &mut Entries, at: &str) -> Result<(), NotKept> {
    let mut seen = BTreeSet::new();
    let mut unclear: BTreeSet<String> = report.unclear.into_iter().collect();
    let mut counts: BTreeMap<u8, (usize, usize)> = BTreeMap::new();
    let mut ready = BTreeMap::<u8, usize>::new();
    let mut ids = BTreeSet::new();
    for card in report.cards {
        let id = &card.key;
        if !ids.insert(id.clone()) || id.len() > 64 {
            return Err(BAD_REPORT.into());
        }
        let path = [CARDS.name, id.as_str()];
        let old = entries.get(&path).and_then(|p| serde_json::from_value(p.clone()).ok());
        let Some(goal) = GOALS.get(id) else { unclear.insert(id.clone()); continue };
        let Some(progress) = card.resolve(goal, old.as_ref(), at) else { unclear.insert(id.clone()); continue };
        let group = counts.entry(goal.group_no).or_default();
        group.0 += progress.cleared;
        group.1 += goal.tiers.len();
        if progress.state == State::Ready {
            *ready.entry(goal.group_no).or_default() += 1;
            if progress.stage.is_none() {
                unclear.insert(id.clone());
            }
        }
        entries.set(&path, Some(json!(progress)));
        seen.insert(id.clone());
    }
    if seen.is_empty() && unclear.is_empty() {
        return Err(NotKept::Nothing);
    }
    // Hidden and gated cards can be absent. A changed or missing ordinary row, or
    // a previously recorded card that vanished, cannot prove complete coverage.
    let credible = GOALS.values().all(|g| seen.contains(&g.key)
        || (g.visibility != "普通" && entries.get(&[CARDS.name, &g.key]).is_none()));
    let totals = counts.len() == report.groups.len() && counts.iter().all(|(group, &(done, total))| {
        report.groups.get(group).is_some_and(|&(n, d)| d == total && n <= d && n >= done
            && n - done <= ready.get(group).copied().unwrap_or_default())
    });
    let whole = report.whole && credible && totals && unclear.is_empty();
    let last_full = if whole { Some(at.to_owned()) } else {
        entries.get(&[SCAN.name]).and_then(|s| s["last_full"].as_str()).map(str::to_owned)
    };
    entries.set(&[SCAN.name], Some(json!(Summary { at: at.into(), whole, last_full, groups: report.groups, seen, unclear })));
    Ok(())
}

pub(super) fn keep_scan(root: &Path, mut scan: Found) -> Result<Kept, NotKept> {
    if !scan.certain {
        return Err(NotKept::Unsure);
    }
    let mut report: Report = scan.read()?;
    report.whole &= !scan.broke_off;
    if report.cards.len() > 512 || report.unclear.len() > 512 || report.groups.values().any(|&(n,d)| n > d || d > 2048) {
        return Err(BAD_REPORT.into());
    }
    let mut record = scan.open(root, &FILES, &FORM)?;
    record.put(|locked, key, entries, at| {
        merge(report, entries, at)?;
        Ok::<_, NotKept>(FILES.save(locked, key, &entries.file(&FORM, at))?)
    })?;
    record.kept()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::make_temp_root;
    use crate::account_records::AccountRecord;

    const ACCOUNT: &str = "CN:500000001";

    fn scan(session: &str, cards: Value) -> Found {
        let fields = json!({"cards":cards,"groups":{},"whole":false,"unclear":[]});
        let mut scan = Found::now(ACCOUNT, true, fields.as_object().unwrap().clone());
        scan.session = session.into();
        scan
    }

    #[test]
    fn the_catalog_has_unique_stage_identifiers_and_known_totals() {
        let mut total = (0, 0, 0);
        for goal in GOALS.values() {
            let mut luca = BTreeSet::new();
            let mut previous = 0;
            for reward in &goal.tiers {
                assert!(reward.target > previous && luca.insert(reward.luca));
                previous = reward.target;
                total.0 += 1;
                total.1 += reward.footprints;
                total.2 += reward.luca;
            }
        }
        assert_eq!(GOALS.len(), 78);
        assert_eq!(total, (254, 77100, 779));
        assert_eq!(GOALS.values().filter(|g| g.visibility == "隐藏").count(), 13);
    }

    #[test]
    fn a_lower_counter_keeps_the_cleared_stage_and_partial_scans_leave_other_cards_alone() {
        let root = make_temp_root("journal");
        let read = || AccountRecord::footprints.read(&root, Some(ACCOUNT)).unwrap();
        keep_scan(&root, scan("first", json!([
            {"key":"FP075","current":14,"target":20,"lit":1},
            {"key":"FP038","current":0,"target":10}
        ]))).unwrap();
        keep_scan(&root, scan("second", json!([{"key":"FP075","current":3,"target":20,"lit":1}]))).unwrap();
        let result = read();
        assert_eq!(result["cards"]["FP075"]["current"], 3);
        assert_eq!(result["cards"]["FP075"]["cleared"], 1);
        assert_eq!(result["cards"]["FP038"]["current"], 0);
        assert_eq!(result["scan"]["seen"], json!(["FP075"]));
        keep_scan(&root, scan("second", json!([{"key":"FP075","current":7,"target":20}]))).unwrap();
        assert_eq!(read(), result);
        keep_scan(&root, scan("bad", json!([{"key":"FP075","current":3,"target":10}]))).unwrap();
        assert_eq!(read()["scan"]["unclear"], json!(["FP075"]));
        assert_eq!(read()["cards"]["FP075"], result["cards"]["FP075"]);
        let mut unknown = scan("unsure", json!([]));
        unknown.certain = false;
        assert_eq!(keep_scan(&root, unknown), Err(NotKept::Unsure));
        assert!(AccountRecord::footprints.update(&root, ACCOUNT, json!({"cards":{}}).as_object().unwrap()).is_err());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_button_does_not_mean_a_known_counter_or_a_claim() {
        let resolve = |card: Value| serde_json::from_value::<Card>(card).unwrap().resolve(&GOALS["FP001"], None, "now");
        let ready = resolve(json!({"key":"FP001","ready":true,"points":300,"luca":2})).unwrap();
        assert_eq!((ready.state, ready.stage, ready.current, ready.cleared), (State::Ready, Some(2), None, 1));
        let uncertain = resolve(json!({"key":"FP001","ready":true,"points":300})).unwrap();
        assert_eq!(uncertain.stage, None);
        let after = resolve(json!({"key":"FP001","current":52,"target":100,"points":300,"luca":3})).unwrap();
        assert_eq!((after.state, after.stage, after.current), (State::Progress, Some(3), Some(52)));
        assert!(resolve(json!({"key":"FP001","current":52,"target":100,"luca":2})).is_none());
        assert!(resolve(json!({"key":"FP001","current":50,"target":50})).is_none());
    }
}
