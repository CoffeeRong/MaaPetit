//! A short-lived host helper. Only the automatic publisher receives its client identifier.
use super::*;
use std::{
    fs,
    io::{Read, Write},
    path::Path,
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Batch {
    window_key: String,
    #[serde(default)]
    client_token: Option<String>,
    #[serde(default)]
    tokens: Tokens,
}

fn update(root: &Path, batch: Batch) -> Result<String, String> {
    let file = PublicationFile::lock(root, "auto")?;
    let path = root.join("config/aggregator/publish_state.json");
    let current = file.read()?;
    let mut records: Records = match current.as_deref() {
        Some(data) => serde_json::from_str(data).map_err(|_| UNAVAILABLE)?,
        None => Records::default(),
    };
    let old = match fs::read_to_string(&path) {
        Ok(data) => Some(data),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(_) => return Err(UNAVAILABLE.into()),
    };
    if let Some(data) = &old {
        let legacy: Snapshot =
            serde_json::from_str(data.trim_start_matches('\u{feff}')).map_err(|_| UNAVAILABLE)?;
        if legacy.client_token.as_ref().is_some_and(|v| v.len() < 16)
            || legacy.owners.keys().any(|k| k != "shop_items")
        {
            return Err(UNAVAILABLE.into());
        }
        records.import(legacy).map_err(|_| UNAVAILABLE)?;
    }
    let client = records
        .secrets
        .client_token
        .get_or_insert_with(random_id)
        .clone();
    let group = records.active(ShopItems);
    if batch.window_key != group.window_key
        || (!batch.tokens.is_empty() && batch.client_token.as_ref() != Some(&client))
    {
        return Err(UNAVAILABLE.into());
    }
    for (id, token) in batch.tokens {
        if !valid_id(&id) || !valid_token(&token) {
            return Err(UNAVAILABLE.into());
        }
        group.tokens.insert(id, token);
    }
    let data = serde_json::to_string(&records).map_err(|_| UNAVAILABLE)?;
    if current.as_deref() != Some(data.as_str()) {
        file.save(&data)?;
    }
    if let Some(original) = old {
        if fs::read_to_string(&path).map_err(|_| UNAVAILABLE)? != original {
            return Err(UNAVAILABLE.into());
        }
        fs::remove_file(path).map_err(|_| UNAVAILABLE)?;
    }
    Ok(client)
}

fn serve() -> Result<(), String> {
    let root = std::env::var_os("MAAPETIT_DATA_DIR").ok_or(UNAVAILABLE)?;
    let batch = serde_json::from_reader(std::io::stdin().lock().take(256 * 1024))
        .map_err(|_| UNAVAILABLE)?;
    let client = update(Path::new(&root), batch)?;
    std::io::stdout()
        .write_all(client.as_bytes())
        .map_err(|_| UNAVAILABLE.into())
}

pub fn run_agent_store() {
    if std::env::args_os()
        .nth(1)
        .is_some_and(|v| v == "--aggregator-agent-store")
    {
        std::process::exit(if serve().is_ok() { 0 } else { 1 });
    }
}
