//! Shared island frame model, interaction targets and analytics.
//! Rendering is Windows-only. The data model has no dependency on the desktop shell.
use serde::Deserialize;

pub mod comparison;
pub mod data;
pub mod harvest;
pub mod input;
#[cfg(windows)]
mod renderer;
pub mod strategy;
#[cfg(windows)]
pub use renderer::*;
#[cfg(windows)]
pub mod window;

#[derive(Clone, PartialEq, Deserialize, Default)]
pub struct Capsule {
    #[serde(skip)]
    pub drawer: Option<Drawer>,
    #[serde(skip)]
    pub panel: Option<Panel>,
    #[serde(default)]
    pub scene: String,
    pub width: u32,
    pub height: u32,
    pub theme: String,
    pub opacity: f32,
    pub today: bool,
    pub locked: bool,
    pub show_dot: bool,
    pub danger: bool,
    pub session: String,
    pub version: String,
    pub delta: String,
    pub labels: [String; 4],
    pub values: [String; 4],
    pub status: String,
    pub detail: String,
    pub progress: f32,
    #[serde(default)]
    pub shimmer: f32,
    pub accent: u32,
}

#[derive(Clone, PartialEq)]
pub enum Panel {
    Harvest { metrics: Vec<(String, String)> },
    Debug { rows: Vec<(String, bool)> },
}

#[derive(Clone, PartialEq, Default, serde::Deserialize)]
#[serde(default)]
pub struct History {
    pub count: usize,
    pub average: f32,
    pub mode: usize,
    pub best: u64,
    pub recent: Vec<Recent>,
    pub names: Vec<[String; 2]>,
    pub unit: String,
    pub modes: Vec<String>,
}

#[derive(Clone, PartialEq, serde::Deserialize)]
pub struct Recent {
    pub key: u64,
    pub cph: f32,
    pub time: String,
    pub selected: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Metric {
    pub label: &'static str,
    pub values: [String; 2],
    pub bars: [f32; 2],
    pub delta: String,
    pub improvement: f64,
}

#[derive(Clone, Debug, PartialEq)]
pub struct VersionList {
    pub cards: Vec<VersionCard>,
    pub offset: usize,
    pub count: usize,
    pub modes: Vec<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct VersionCard {
    pub title: String,
    pub summary: String,
    pub rate: String,
    pub detail: String,
    pub fraction: f32,
    pub best: bool,
    pub delta: Option<f64>,
}

#[derive(Default, Clone, PartialEq, serde::Deserialize)]
#[serde(default)]
pub struct StrategyPanel {
    pub scopes: Vec<String>,
    pub scope: usize,
    pub views: Vec<String>,
    pub view: usize,
    pub rows: Vec<[String; 4]>,
    pub header: [String; 5],
    pub minimum: String,
    pub goal: usize,
    pub goal_labels: [String; 2],
    pub offset: usize,
    pub count: usize,
}

#[derive(Default, Clone, Debug, PartialEq, serde::Deserialize)]
#[serde(default)]
pub struct SpeciesEntry {
    pub name: String,
    pub rarity: String,
    pub radiant: bool,
    pub count: u64,
    pub revenue: String,
}

#[derive(Default, Clone, Debug, PartialEq, serde::Deserialize)]
#[serde(default)]
pub struct SpeciesPanel {
    pub title: String,
    pub meta: String,
    pub empty: String,
    pub empty_filter: String,
    pub radiant_badge: String,
    pub latest_badge: String,
    pub latest_time: String,
    pub latest_name: String,
    pub latest_rarity: String,
    pub latest_radiant: bool,
    pub summary: String,
    pub filters: [String; 4],
    pub counts: [u64; 4],
    pub filter: u8,
    pub items: Vec<SpeciesEntry>,
    pub offset: usize,
    pub total_rows: usize,
}

#[derive(Clone, PartialEq, Default)]
pub struct Drawer {
    pub details: Vec<String>,
    pub selection: Option<(String, String)>,
    pub filters: Vec<String>,
    pub trend: Vec<[f32; 5]>,
    pub trend_title: String,
    pub trend_empty: String,
    pub unit: String,
    pub trend_labels: Vec<String>,
    pub species: Option<SpeciesPanel>,
    pub history: Option<History>,
    pub versions: Option<VersionList>,
    pub strategy: Option<StrategyPanel>,
    pub mode: usize,
    pub metrics: Vec<Metric>,
    pub hidden: u8,
    pub point: Option<usize>,
    pub top: u32,
    pub debug: bool,
    pub controls: Vec<(String, bool)>,
    pub rows: Vec<(String, bool)>,
    pub offset: usize,
    pub count: usize,
    pub capacity: usize,
    pub status: String,
    pub scroll_hover: bool,
    pub menu: bool,
    pub more: String,
}

impl Capsule {
    pub fn compact(&self) -> bool {
        self.show_dot && self.width == self.height
    }

    pub fn valid(&self) -> bool {
        (self.compact() || (120..=4096).contains(&self.width))
            && (32..=2048).contains(&self.height)
            && (0.0..=1.0).contains(&self.progress)
            && (0.0..=1.0).contains(&self.shimmer)
            && (0.45..=0.95).contains(&self.opacity)
            && matches!(self.theme.as_str(), "dark" | "light" | "aurora")
            && self
                .labels
                .iter()
                .chain(&self.values)
                .chain([
                    &self.scene,
                    &self.session,
                    &self.version,
                    &self.delta,
                    &self.status,
                    &self.detail,
                ])
                .all(|s| s.len() <= 1024)
    }
}

#[derive(Clone, Copy)]
pub struct Scrollbar {
    pub top: f32,
    pub height: f32,
    pub thumb: f32,
    pub length: f32,
    pub max: usize,
}

impl Drawer {
    pub fn scrollbar(&self) -> Option<Scrollbar> {
        let (offset, count, limit, start, height) = if let Some(v) = &self.versions {
            (v.offset, v.count, 4, 71., 298.)
        } else if let Some(s) = &self.strategy {
            (s.offset, s.count, 5, 181., 134.)
        } else if let Some(sp) = &self.species {
            (sp.offset, sp.total_rows, 5, 234., 126.)
        } else {
            let start = if self.debug {
                69.
            } else if self.controls.len() == 4 {
                215.
            } else {
                33.
            };
            (self.offset, self.count, self.capacity, start, 184.)
        };
        if count <= limit || limit == 0 {
            return None;
        }
        let top = self.top as f32 + start;
        let length = (height * limit as f32 / count as f32).max(16.);
        let max = count - limit;
        let thumb = top + (height - length) * offset.min(max) as f32 / max as f32;
        Some(Scrollbar {
            top,
            height,
            thumb,
            length,
            max,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Capsule {
        Capsule {
            drawer: None,
            panel: None,
            scene: "fish".into(),
            width: 484,
            height: 115,
            theme: "dark".into(),
            opacity: 0.94,
            locked: false,
            today: false,
            show_dot: false,
            danger: false,
            session: "本次自动化待开始".into(),
            version: String::new(),
            delta: String::new(),
            labels: ["已钓鱼数", "实际效率", "预估效率", "预计收益"].map(String::from),
            values: ["0条", "—/时", "—/时", "—"].map(String::from),
            status: "待机中".into(),
            detail: "开始自动钓鱼后将实时展示抛竿、瞄准、收线与巡逻状态".into(),
            progress: 0.0,
            shimmer: 0.0,
            accent: 0x94a3b8,
        }
    }

    #[test]
    fn invalid_dimensions_and_unbounded_text_never_reach_dib() {
        let mut f = sample();
        assert!(f.valid());
        f.width = u32::MAX;
        assert!(!f.valid());
        f.width = 484;
        f.detail = "x".repeat(1025);
        assert!(!f.valid());
    }

    #[test]
    fn shimmer_validation_rejects_nan_and_out_of_range_values() {
        let mut f = sample();
        for valid in [0.0_f32, 0.25, 1.0] {
            f.shimmer = valid;
            assert!(f.valid(), "expected shimmer={valid} to be valid");
        }
        for invalid in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -0.01, 1.01] {
            f.shimmer = invalid;
            assert!(!f.valid(), "expected shimmer={invalid} to be invalid");
        }
    }

    #[cfg(windows)]
    #[test]
    fn premultiplied_capsules_have_transparent_corners_across_themes_and_dpi() {
        let mut f = sample();
        for scale in [100, 125, 150, 175] {
            f.width = 484 * scale / 100;
            f.height = (115 * scale + 50) / 100;
            for theme in ["light", "dark", "aurora"] {
                f.theme = theme.into();
                f.detail = "Long text · 超长文本 ".repeat(18);
                let pixels = crate::render(&f).unwrap();
                assert_eq!(pixels.len(), (4 * f.width * f.height) as usize);
                assert_eq!(pixels[3], 0);
                assert!(pixels
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .all(|p| p[0] <= p[3] && p[1] <= p[3] && p[2] <= p[3]));
                assert!(pixels.as_chunks::<4>().0.iter().any(|p| p[3] > 200));
            }
        }
    }
}
