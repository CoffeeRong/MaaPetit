//! One catalog for the island page, overlay and navigation admission checks.
use super::{read_json_limited, resolve_island_dir, MinimapOverridesPatch};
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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tree_review_of: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub display_bounds: Option<[u32; 4]>,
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

/// Publication uses an updating marker while replacing files. Never hand an
/// image or annotations read across that boundary to the previous canvas.
pub(super) fn check_revision(dir: &Path, expected: &str) -> Result<(), String> {
    let meta = read_json_limited(&dir.join("pano_meta.json"))?.ok_or("岛屿未初始化")?;
    if expected.is_empty() || revision(&meta) != expected {
        return Err("地图已更新，请刷新后重试。".into());
    }
    Ok(())
}

/// A previous scan may have retired a marked ID. Keep that reservation, but
/// accept new corrections only for trees visible in this revision.
pub(super) fn validate_tree_marks(objects: &Value, existing: &Value, changes: &Value) -> Result<(), String> {
    let active: std::collections::HashSet<_> = objects["trees"].as_array().into_iter().flatten()
        .filter(|tree| tree["removed"] != true)
        .filter_map(|tree| tree["id"].as_str())
        .collect();
    for (id, mark) in changes["tree_marks"].as_object().into_iter().flatten() {
        if existing["tree_marks"][id] != *mark && !active.contains(id.as_str()) {
            return Err("树木已变化，请刷新后重试。".into());
        }
    }
    Ok(())
}

impl IslandSummary {
    pub(super) fn validate_edits(&self, patch: &MinimapOverridesPatch, revision: u64) -> Result<(), String> {
        if self.map_revision.is_empty() || patch.map_revision.as_deref() != Some(&self.map_revision) {
            return Err("地图已更新，请刷新后再编辑。".into());
        }
        if patch.expected_revision != Some(revision) {
            return Err("标记已在其他窗口变更，请刷新后重试。".into());
        }
        let (width, height) = (f64::from(self.pano_w), f64::from(self.pano_h));
        if let Some(marks) = &patch.tree_marks {
            if marks.len() > 4096 || marks.keys().any(|id| id.trim().is_empty() || id.len() > 128) {
                return Err("树木标记无效，请刷新。".into());
            }
        }
        if let Some(pins) = &patch.map_pins {
            if pins.len() > 256 || pins.iter().any(|pin| {
                pin.name.trim().is_empty() || pin.name.chars().count() > 64
                    || !(0.0..width).contains(&pin.x) || !(0.0..height).contains(&pin.y)
            }) {
                return Err("标记名称或坐标无效。".into());
            }
        }
        if let Some(blocks) = &patch.nav_blocks {
            if blocks.len() > 256 || blocks.iter().any(|&[x, y, w, h]| {
                !(x >= 0.0 && y >= 0.0 && w > 0.0 && h > 0.0 && x + w <= width && y + h <= height)
            }) {
                return Err("禁行区超出地图范围或数量上限。".into());
            }
        }
        Ok(())
    }

    pub(super) fn load(id: &str) -> Result<Self, String> {
        let dir = resolve_island_dir(id)?;
        let meta = read_json_limited(&dir.join("pano_meta.json"))?.ok_or("岛屿未初始化")?;
        let obj = read_json_limited(&dir.join("objects.json")).ok().flatten();
        let edits = read_json_limited(&dir.join("user_overrides.json"))?.unwrap_or_default();
        let mut fruit = 0;
        let mut plain = 0;
        for tree in obj
            .as_ref()
            .and_then(|v| v["trees"].as_array())
            .into_iter()
            .flatten()
        {
            let mark = edits["tree_marks"][tree["id"].as_str().unwrap_or_default()].as_str();
            if tree["removed"] != true && mark != Some("ignore") {
                if mark == Some("fruit") || (mark.is_none() && tree["species"] == "fruit") {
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
        let display_bounds = serde_json::from_value::<[u32; 4]>(
            meta["scan_alignment"]["display_bounds"].clone(),
        )
        .ok()
        .filter(|&[x, y, w, h]| {
            w > 0 && h > 0 && x.checked_add(w).is_some_and(|r| r <= pano_w)
                && y.checked_add(h).is_some_and(|b| b <= pano_h)
        });
        // Old scans can have a valid grid file for a different island.
        // Keep the original photo and marks visible without offering a route.
        let visual = meta["map_source"] == "visual"
            || (meta["map_source"] != "game_cache"
                && !meta["game_cache"].is_null()
                && meta["terrain_evidence"]["confirmed"] != true);
        Self {
            display_bounds,
            island_id: name.to_string(),
            map_revision: revision(meta).to_owned(),
            map_source: if visual {
                "visual".to_owned()
            } else {
                meta["map_source"].as_str().unwrap_or("pano").to_owned()
            },
            has_scan: meta["map_source"] != "game_cache" && dir.join("pano_rect.png").is_file(),
            has_grid: !visual && dir.join("grid.npz").is_file(),
            has_preview: !visual && dir.join("cache_terrain.png").is_file(),
            has_terrain: !visual && meta["has_terrain"]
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
            tree_review_of: meta["tree_review_of"].as_str().filter(|s| !s.is_empty()).map(str::to_owned),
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
    fn review_copies_keep_the_original_id_separate_from_the_navigation_target() {
        let meta = json!({"tree_review_of":"origin", "map_revision":"v2","pano_w":48,"pano_h":32});
        let copy = IslandSummary::read("copy", Path::new("absent"), &meta, 3, 4);
        assert_eq!(copy.island_id, "copy");
        assert_eq!(copy.tree_review_of.as_deref(), Some("origin"));
        assert_eq!(copy.tree_count, 7);
    }

    #[test]
    fn editing_tree_marks_requires_an_active_or_unchanged_id() {
        let objects = json!({"trees":[{"id":"oak"},{"id":"retired","removed":true}]});
        let old = json!({"tree_marks":{"retired":"ignore"}});
        let edits = json!({"tree_marks":{"oak":"plain","retired":"ignore"}});
        assert!(validate_tree_marks(&objects, &old, &edits).is_ok());
        assert!(validate_tree_marks(&objects, &Value::Null, &edits).is_err());
        assert!(validate_tree_marks(&objects, &old, &json!({"tree_marks":{"missing":"fruit"}})).is_err());
    }

    #[test]
    fn edits_require_current_map_and_revision_and_bounded_blocks() {
        let map = IslandSummary::read(
            "x", Path::new("."), &json!({"map_revision":"v2", "pano_w":64, "pano_h":32}), 0, 0,
        );
        let mut patch = MinimapOverridesPatch {
            nav_blocks: Some(vec![[8.0, 8.0, 56.0, 24.0]]),
            ..Default::default()
        };
        assert!(map.validate_edits(&patch, 0).is_err());
        patch.map_revision = Some("v2".into());
        patch.expected_revision = Some(1);
        assert!(map.validate_edits(&patch, 1).is_ok());
        assert!(map.validate_edits(&patch, 2).is_err());
        patch.nav_blocks = Some(vec![[8.0, 8.0, 56.1, 24.0]]);
        assert!(map.validate_edits(&patch, 1).is_err());
        patch.nav_blocks = Some(vec![[1.0, 3.0, 5.0, -1.0]]);
        assert!(map.validate_edits(&patch, 1).is_err());
    }

    #[test]
    fn visual_photos_never_inherit_a_route_from_stale_sidecars() {
        let temp = tempfile::tempdir().unwrap();
        for name in ["pano_rect.png", "cache_terrain.png", "grid.npz"] {
            std::fs::write(temp.path().join(name), [1]).unwrap();
        }
        let meta = json!({"map_source":"visual", "has_terrain":true, "game_cache":{}});
        let map = IslandSummary::read("island", temp.path(), &meta, 3, 2);
        assert!(map.has_scan && map.tree_count == 5);
        assert!(!map.has_preview && !map.has_terrain && !map.has_grid);
    }

    #[test]
    fn old_photo_fusions_require_independent_confirmation() {
        let temp = tempfile::tempdir().unwrap();
        for name in ["pano_rect.png", "cache_terrain.png", "grid.npz"] {
            std::fs::write(temp.path().join(name), [1]).unwrap();
        }
        for confirmed in [json!(null), json!(false), json!(1), json!("true"), json!(true)] {
            let meta = json!({"game_cache":{"scene":2}, "has_terrain":true,
                              "terrain_evidence":{"confirmed":confirmed}});
            let map = IslandSummary::read("island", temp.path(), &meta, 3, 2);
            assert!(map.has_scan);
            assert_eq!(map.has_grid, confirmed == true);
            assert_eq!(map.has_terrain, confirmed == true);
            assert_eq!(map.has_preview, confirmed == true);
            assert_eq!(map.map_source == "visual", confirmed != true);
        }
    }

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

    #[test]
    fn display_extent_keeps_observed_tidal_edge_without_accepting_overflow() {
        for (bounds, valid) in [
            ([0_u32, 8, 208, 184], true), ([0, 0, 1, 0], false), ([0, 12, 208, 181], false),
            ([u32::MAX, 8, 2, 184], false), ([2, 8, 208, 184], false),
        ] {
            let meta = json!({"pano_w":208, "pano_h":192, "scan_alignment":{"display_bounds":bounds}});
            let map = IslandSummary::read("m", Path::new("absent"), &meta, 0, 0);
            assert_eq!(map.display_bounds, valid.then_some(bounds));
        }
    }
}
