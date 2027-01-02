//! Cooking works on a snapshot. The caller can discard it for an estimate or commit
//! the result under the account lock. Both paths use the same operation.
use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use super::{file, Ingredients, Number, MAX_COUNT, MAX_MATERIALS, MAX_STARS};
use crate::balance::{calibrate, decide, Calibrations, Order};
use crate::materials::{valid_material_id, Material, MATERIALS};
use crate::number::Touched;

pub type Levels = BTreeMap<usize, u64>;
type Window = (u64, u64);

#[derive(Deserialize, Copy, Clone, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Read,
    Used,
    Maybe,
}

#[derive(Deserialize)]
pub struct Event {
    pub how: Kind,
    pub levels: Vec<(String, Levels)>,
    pub observed: BTreeMap<String, Window>,
    // None for direct, untimed inventory operations.
    pub noted_us: Option<u64>,
    pub at: Option<String>,
}

#[derive(Default, Serialize)]
pub struct Applied {
    // Receipts keep the observed order for the cooking log.
    done: Vec<(String, u64)>,
    left_out: Vec<String>,
    covered: BTreeSet<String>,
    review: BTreeSet<String>,
}

impl Ingredients {
    fn observed(&mut self, id: &str, levels: &Levels, at: Option<&str>) -> bool {
        let size = if levels.contains_key(&0) { 1 } else { MAX_STARS };
        if levels.is_empty()
            || (size == 1 && levels.len() != 1)
            || self.numbers.get(id).is_some_and(|old| old.len() != size)
            || (!self.numbers.contains_key(id) && self.numbers.len() >= MAX_MATERIALS)
        {
            return false;
        }
        let mut entered = vec![None; size];
        for (&star, &count) in levels {
            let mut number = Number::read(Some(count), "");
            number.at = at.map(str::to_owned);
            entered[star.saturating_sub(1)] = Some(number);
        }
        if self.enter(id, entered).is_none() {
            return false;
        }
        self.updated_at = at.map(str::to_owned);
        true
    }

    /// Spend known levels before unassigned units. When only older counts exist,
    /// keep their age and never turn a depleted old stack into a confirmed zero.
    fn spend(&mut self, id: &str, used: &Levels, uncertain: bool) -> bool {
        let Some(numbers) = self.numbers.get_mut(id) else { return false };
        let old = numbers.iter().flatten().all(|n| n.old);
        let size = numbers.len();
        let mut unclear = Vec::new();
        if uncertain {
            for (index, n) in numbers.iter().enumerate() {
                let star = if size > 1 { index + 1 } else { 0 };
                if (used.contains_key(&0) || used.contains_key(&star)) && n.as_ref().is_some_and(|n| n.count > Some(0)) {
                    unclear.push(star);
                }
            }
        }
        for (&star, &count) in used.range(1..).chain(used.get_key_value(&0)) {
            let mut left = count;
            for (index, slot) in numbers.iter_mut().enumerate() {
                if size == MAX_STARS && star != 0 && star != index + 1 {
                    continue;
                }
                if let Some(n) = slot.as_mut().filter(|n| n.old == old) {
                    left -= n.take_up_to(left);
                    if n.old && n.count == Some(0) {
                        *slot = None;
                    }
                }
            }
        }
        if numbers.iter().all(Option::is_none) {
            self.numbers.remove(id);
        }
        for star in unclear {
            let rank = MATERIALS.get(id).map(|m| m.rank);
            let stack = json!({"rank":rank, "stars":star, "count":null, "material":id});
            if !self.stacks.contains(&stack) {
                self.stacks.push(stack);
            }
        }
        true
    }

    pub(crate) fn apply(&mut self, adjusted: &Calibrations, event: Event) -> Applied {
        let mut result = Applied::default();
        let reading = event.how == Kind::Read;
        for (id, mut levels) in event.levels {
            if !valid_material_id(&id) || levels.is_empty() || levels.iter().any(|(&s, &n)| s > MAX_STARS || n > MAX_COUNT) {
                result.left_out.push(id);
                continue;
            }
            let window = event.observed.get(&id).copied().or(event.noted_us.map(|t| (t, t)));
            if let Some((start, end)) = window {
                levels.retain(|&star, _| match self.order(&id, star, start, end, reading.then_some(adjusted), false) {
                    Order::Apply => true,
                    Order::Covered => {
                        result.covered.insert(id.clone());
                        false
                    }
                    Order::Review => {
                        result.review.insert(id.clone());
                        false
                    }
                });
            }
            if levels.is_empty() {
                continue;
            }
            let accepted = if reading {
                self.observed(&id, &levels, event.at.as_deref())
            } else {
                self.spend(&id, &levels, event.how == Kind::Maybe)
            };
            if !accepted {
                result.left_out.push(id);
                continue;
            }
            if let (true, Some((_, end))) = (reading, window) {
                self.note_balance(&id, levels.keys().copied(), end);
            }
            result.done.push((id, levels.values().sum()));
        }
        result
    }

    pub(crate) fn note_balance(&mut self, id: &str, stars: impl Iterator<Item = usize>, end: u64) {
        let levels = stars.map(|s| s.saturating_sub(1)).collect();
        calibrate(&mut self.calibrated_us, Touched::from([(id.to_owned(), levels)]), end);
    }

    pub(crate) fn order(
        &self,
        id: &str,
        star: usize,
        start: u64,
        end: u64,
        adjusted: Option<&Calibrations>,
        cached: bool,
    ) -> Order {
        let size = MATERIALS.get(id).map_or_else(|| self.numbers.get(id).map_or(MAX_STARS, Vec::len), Material::levels);
        let range = if star == 0 { 0..size } else { star - 1..star };
        decide(&self.calibrated_us, adjusted, id, range, start, end, cached)
    }

    pub(crate) fn query(&self, id: &str) -> Value {
        let item = self.item(id);
        let levels: Vec<_> =
            item.levels.iter().map(|level| (level.count, level.sure && !level.maybe && !item.starless)).collect();
        let standing = self.numbers.get(id).and_then(|row| {
            if row.iter().flatten().any(|n| n.old) || self.stacks.iter().any(|s| s["material"] == id) {
                return None;
            }
            row.iter().flatten().map(|n| n.count).sum::<Option<u64>>()
        });
        json!({"levels":levels, "standing":standing})
    }

    pub(crate) fn has_numbers(&self) -> bool {
        !self.numbers.is_empty()
    }

    pub(crate) fn numbers(&self) -> Value {
        let mut out = json!({});
        for (id, row) in &self.numbers {
            out[id] = Value::Array(
                row.iter()
                    .map(|slot| match slot {
                        None => Value::Null,
                        Some(n) => json!([n.count, n.old]),
                    })
                    .collect(),
            );
        }
        out
    }

    pub(crate) fn changed_levels(&self, before: &Self) -> Touched {
        let mut changed = Touched::new();
        for id in self.numbers.keys().chain(before.numbers.keys()).collect::<BTreeSet<_>>() {
            let old = before.numbers.get(id);
            let new = self.numbers.get(id);
            let prior = before.calibrated_us.get(id).copied().unwrap_or_default();
            let now = self.calibrated_us.get(id).copied().unwrap_or_default();
            for i in 0..MAX_STARS {
                if old.and_then(|r| r.get(i)?.as_ref()) != new.and_then(|r| r.get(i)?.as_ref()) || prior[i] != now[i] {
                    changed.entry(id.clone()).or_default().insert(i);
                }
            }
        }
        changed
    }

    pub(crate) fn clean_stacks(stacks: &[Value]) -> Option<Vec<Value>> {
        if stacks.len() > MAX_MATERIALS {
            return None;
        }
        stacks.iter().map(file::clean_unresolved).collect()
    }
}
