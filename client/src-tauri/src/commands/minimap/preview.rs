//! 未确认坐标的拼接图只能从固定路径读取，不能作为岛屿或图层传给规划器。
use super::{islands_root_dir, MAX_PANO_BYTES};
use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use serde::Serialize;
use std::fs::File;
use std::io::{ErrorKind, Read};
use std::path::Path;
use std::time::UNIX_EPOCH;

const PREVIEW: &str = "unregistered-preview.png";

#[derive(Serialize)]
pub struct ScanPreview {
    revision: String,
    modified_ms: u64,
    image: Option<String>,
}

fn read_preview(root: &Path, requested: Option<&str>) -> Result<Option<ScanPreview>, String> {
    let path = root.join(PREVIEW);
    match path.symlink_metadata() {
        Err(err) if err.kind() == ErrorKind::NotFound => return Ok(None),
        Ok(meta) if meta.is_file() => {}
        _ => return Err("无法读取扫描预览文件。".into()),
    }
    // 同一个文件句柄检查版本并按需读取，避免轮询时传输整图或跨版本读取。
    let file = File::open(&path).map_err(|e| e.to_string())?;
    let meta = file.metadata().map_err(|e| e.to_string())?;
    if !(8..=MAX_PANO_BYTES).contains(&meta.len()) {
        return Err("扫描预览大小异常。".into());
    }
    let modified = meta
        .modified()
        .map_err(|e| e.to_string())?
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?;
    let revision = format!("{}-{}", modified.as_nanos(), meta.len());
    let image = if requested == Some(revision.as_str()) {
        let mut bytes = Vec::new();
        file.take(MAX_PANO_BYTES + 1)
            .read_to_end(&mut bytes)
            .map_err(|e| e.to_string())?;
        if bytes.len() as u64 != meta.len() || !bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
            return Err("无效的扫描预览。".into());
        }
        Some(format!("data:image/png;base64,{}", BASE64.encode(bytes)))
    } else {
        None
    };
    Ok(Some(ScanPreview {
        revision,
        modified_ms: modified.as_millis() as u64,
        image,
    }))
}

#[tauri::command]
pub async fn get_scan_preview(revision: Option<String>) -> Result<Option<ScanPreview>, String> {
    let root = islands_root_dir()?;
    tauri::async_runtime::spawn_blocking(move || read_preview(&root, revision.as_deref()))
        .await
        .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preview_is_optional_versioned_and_never_an_island() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path();
        assert!(read_preview(root, None).unwrap().is_none());
        let path = root.join(PREVIEW);
        std::fs::write(&path, b"\x89PNG\r\n\x1a\nimage").unwrap();
        let info = read_preview(root, None).unwrap().unwrap();
        assert!(info.image.is_none());
        let read = || read_preview(root, Some(&info.revision)).unwrap().unwrap().image;
        assert!(read().unwrap().starts_with("data:image/png;base64,"));
        std::fs::write(&path, b"\x89PNG\r\n\x1a\nnew").unwrap();
        assert!(read().is_none());
        assert!(!root.join("pano_meta.json").exists());
    }

    #[test]
    fn rejects_non_images_and_oversized_or_redirected_previews() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path();
        let path = root.join(PREVIEW);
        std::fs::write(&path, b"invalid picture").unwrap();
        let info = read_preview(root, None).unwrap().unwrap();
        assert!(read_preview(root, Some(&info.revision)).is_err());
        File::create(&path).unwrap().set_len(MAX_PANO_BYTES + 1).unwrap();
        assert!(read_preview(root, None).is_err());
        #[cfg(unix)]
        {
            std::fs::remove_file(&path).unwrap();
            std::os::unix::fs::symlink(root.join("other.png"), &path).unwrap();
            assert!(read_preview(root, None).is_err());
        }
    }
}
