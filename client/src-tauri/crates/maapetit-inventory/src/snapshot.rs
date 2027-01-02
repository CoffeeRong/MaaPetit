//! Agent-side transaction on a private copy of one ingredient section.
//! Only tracked snapshots can produce a write set. Persistence belongs to the caller.
use serde::Deserialize;
use serde_json::{json, Value};

use crate::balance::{calibrate, Balances, Calibrations, MAX_STARS};
use crate::ingredients::cooking::Event;
use crate::number::Touched;
use crate::Ingredients;

#[derive(Default)]
pub(crate) struct Snapshot {
    stock: Ingredients,
    original: Option<Ingredients>,
    adjusted: Calibrations,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Request {
    Load { section: Value, balances: Value, track: bool },
    Query { id: String },
    HasNumbers,
    Numbers,
    Complete,
    Section,
    Adjustments,
    Apply { event: Event },
    Order { id: String, star: usize, start: u64, end: u64, reading: bool, cached: bool },
    Note { id: String, stars: Vec<usize>, end: u64 },
    Commit { at: u64 },
    Clean { entries: Vec<Value> },
}

impl Snapshot {
    pub(crate) fn run(&mut self, request: Request) -> Option<Value> {
        let stock = &mut self.stock;
        Some(match request {
            Request::Load { section, balances, track } => {
                let parsed = if section.is_null() { Ingredients::default() } else { Ingredients::parse(&section)? };
                self.adjusted = Balances::parse(&balances)?.adjusted_us;
                self.original = track.then(|| parsed.clone());
                *stock = parsed;
                Value::Null
            }
            Request::Query { id } => stock.query(&id),
            Request::HasNumbers => json!(stock.has_numbers()),
            Request::Numbers => stock.numbers(),
            Request::Complete => json!(stock.complete()),
            Request::Section => stock.section(),
            Request::Adjustments => json!(self.adjusted),
            Request::Apply { event } => json!(stock.apply(&self.adjusted, event)),
            Request::Order { id, star, start, end, reading, cached } => {
                json!(stock.order(&id, star, start, end, reading.then_some(&self.adjusted), cached))
            }
            Request::Note { id, stars, end } => {
                if stars.iter().any(|s| *s > MAX_STARS) {
                    return None;
                }
                stock.note_balance(&id, stars.into_iter(), end);
                Value::Null
            }
            Request::Commit { at } => {
                let original = self.original.as_ref()?;
                if stock == original {
                    return Some(Value::Null);
                }
                let touched: Touched = stock.changed_levels(original);
                let mut adjusted = self.adjusted.clone();
                calibrate(&mut adjusted, touched.clone(), at);
                let section = stock.section();
                // Never replace the account's section with one the host cannot read.
                Ingredients::parse(&section)?;
                let levels: std::collections::BTreeMap<_, Vec<_>> =
                    touched.into_iter().map(|(id, levels)| (id, levels.into_iter().map(|i| i + 1).collect())).collect();
                json!({"section":section, "changed":levels, "adjusted_us":adjusted})
            }
            Request::Clean { entries } => json!(Ingredients::clean_stacks(&entries)?),
        })
    }
}
