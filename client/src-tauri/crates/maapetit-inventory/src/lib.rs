//! Inventory domain shared by the Rust host and the agent. Callers own account
//! selection, locking and persistence. No game, host runtime or path dependencies.
mod balance;
mod ffi;
mod given;
mod ingredients;
mod inventory;
pub mod materials;
mod number;
mod settlement;
mod snapshot;
mod tab;

pub use ingredients::{Ingredients, Reading};
pub use inventory::{Debit, Inventory, Seen, INGREDIENTS};
pub use number::{Touched, MAX_COUNT};
pub use settlement::{Change, Changes, SettlementError};
