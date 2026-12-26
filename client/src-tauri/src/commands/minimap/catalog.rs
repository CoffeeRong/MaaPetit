//! One catalog for the island page, overlay and navigation admission checks.
use super::{read_json_limited, resolve_island_dir};
use serde::Serialize;
use serde_json::Value;
use std::path::Path;

#[derive(Debug, Clone, Serialize)]
pub struct IslandSummary {
    pub island_id: String,
    pub planet_name: String,
    pub pano_w: u32,
    pub pano_h: u32,
    pub tile_px: f64,
    pub tree_count: usize,
    pub fruit_count: usize,
    pub plain_count: usize,
    pub updated_at: String,
    pub map_revision: String,
    pub map_source: String,
    pub has_scan: bool,
    pub has_grid: bool,
    pub has_preview: bool,
    pub has_terrain: bool,
}

fn revision(meta: &Value) -> &str {
    if meta["updating"] == true || !meta.is_object() || meta == &serde_json::json!({}) {
        return "";
    }
    ["map_revision", "updated_at", "built_at"]
        .iter()
        .find_map(|key| meta[*key].as_str().filter(|s| !s.is_empty()))
        .unwrap_or("legacy")
}

impl IslandSummary {
    pub(super) fn load(id: &str) -> Result<Self, String> {
        let dir = resolve_island_dir(id)?;
        let meta = read_json_limited(&dir.join("pano_meta.json"))?.ok_or("岛屿未初始化")?;
        let obj = read_json_limited(&dir.join("objects.json")).ok().flatten();
        let mut fruit = 0;
        let mut plain = 0;
        for tree in obj
            .as_ref()
            .and_then(|v| v["trees"].as_array())
            .into_iter()
            .flatten()
        {
            if tree["removed"] != true {
                if tree["species"] == "fruit" {
                    fruit += 1;
                } else {
                    plain += 1;
                }
            }
        }
        Ok(Self::read(id, &dir, &meta, fruit, plain))
    }

    fn read(name: &str, dir: &Path, meta: &Value, fruit: usize, plain: usize) -> Self {
        let total = fruit + plain;
        let res_px = meta
            .get("tile_px")
            .and_then(Value::as_f64)
            .or_else(|| meta.get("grid_resolution_px").and_then(Value::as_f64))
            .unwrap_or(10.0);
        let cg = meta.get("chunk_grid");
        let wg = meta.get("world_grid");
        let inferred_w = cg
            .and_then(|g| g.get("cells_x"))
            .and_then(Value::as_u64)
            .or_else(|| wg.and_then(|g| g.get("width")).and_then(Value::as_u64))
            .map(|cx| (cx as f64 * res_px).round() as u32)
            .filter(|v| *v > 0);
        let inferred_h = cg
            .and_then(|g| g.get("cells_y"))
            .and_then(Value::as_u64)
            .or_else(|| wg.and_then(|g| g.get("height")).and_then(Value::as_u64))
            .map(|cy| (cy as f64 * res_px).round() as u32)
            .filter(|v| *v > 0);
        let pano_w = meta
            .get("pano_w")
            .and_then(Value::as_u64)
            .map(|v| v as u32)
            .filter(|v| *v > 0)
            .or_else(|| {
                meta.get("canvas_w")
                    .and_then(Value::as_u64)
                    .map(|v| v as u32)
            })
            .or(inferred_w)
            .unwrap_or(0);
        let pano_h = meta
            .get("pano_h")
            .and_then(Value::as_u64)
            .map(|v| v as u32)
            .filter(|v| *v > 0)
            .or_else(|| {
                meta.get("canvas_h")
                    .and_then(Value::as_u64)
                    .map(|v| v as u32)
            })
            .or(inferred_h)
            .unwrap_or(0);
        Self {
            island_id: name.to_string(),
            map_revision: revision(meta).to_owned(),
            map_source: meta["map_source"].as_str().unwrap_or("pano").to_owned(),
            has_scan: meta["map_source"] != "game_cache" && dir.join("pano_rect.png").is_file(),
            has_grid: dir.join("grid.npz").is_file(),
            has_preview: dir.join("cache_terrain.png").is_file(),
            has_terrain: meta["has_terrain"]
                .as_bool()
                .unwrap_or_else(|| meta["game_cache"].is_object()),
            planet_name: meta
                .get("planet_name")
                .and_then(Value::as_str)
                .unwrap_or(name)
                .to_string(),
            pano_w,
            pano_h,
            tile_px: res_px,
            tree_count: total,
            fruit_count: fruit,
            plain_count: plain,
            updated_at: meta
                .get("updated_at")
                .or_else(|| meta.get("built_at"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn maps_are_versioned_and_incomplete_updates_are_not_ready() {
        assert_eq!(
            revision(&json!({"updating":true, "map_revision":"new"})),
            ""
        );
        assert_eq!(
            revision(&json!({"map_revision":"v2", "updated_at":"old"})),
            "v2"
        );
        assert_eq!(revision(&json!({"built_at":"old"})), "old");
        let map = IslandSummary::read(
            "a",
            Path::new("absent"),
            &json!({"map_source":"game_cache", "canvas_w":300,"canvas_h":200,
                    "chunk_grid":{"cells_x":5,"cells_y":8}}),
            2,
            3,
        );
        assert_eq!((map.pano_w, map.pano_h, map.tree_count), (300, 200, 5));
        assert!(!map.has_scan && !map.has_grid && !map.has_preview);
    }
}
