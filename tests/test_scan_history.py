"""Replay inputs remain separate from registered navigation maps."""
from pathlib import Path

import numpy as np
import pytest

from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.map_panorama import StitchedPanorama
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings


def test_profiles_and_expired_snapshot_leave_previous_choice(tmp_path: Path, monkeypatch):
    catalog = ScanHistory(tmp_path / "islands")
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", lambda root: [])
    CacheAccess(tmp_path / "islands").decide("allowed")
    assert catalog.settings() == ScanSettings()
    profile = ScanSettings.parse({"preset": "dense"})
    assert (profile.horizontal, profile.vertical, profile.settle) == (340, 160, 350)
    catalog.save(profile)
    with pytest.raises(ValueError, match="SnapshotChanged"):
        catalog.save(ScanSettings(snapshot="expired"))
    assert catalog.settings() == profile
    assert [profile.coverage_columns(step) for step in (440, 340, 300)] == [6, 8, 9]
    with pytest.raises(ValueError, match="InvalidScan"):
        ScanSettings.parse({"preset": "custom", "horizontal": -1})


def test_offline_scan_slots_reject_torn_inputs_and_stale_replay(tmp_path: Path):
    history = ScanHistory(tmp_path / "islands")
    pixels = np.full((40, 160, 3), 81, np.uint8)
    source = StitchedPanorama(pixels, {"stitch_mode": "planar_grid"}, None)
    key = history.remember(source, pixels, "test", "test")
    restored, center, _, _ = history.restore(key)
    assert np.array_equal(restored.image, pixels) and np.array_equal(center, pixels)
    for _ in range(4):
        latest = history.remember(source, pixels, "test", "test")
    with pytest.raises(ValueError, match="InvalidScan"):
        history.restore(key)
    for f in (tmp_path / "scan-history").glob("*-center.png"):
        f.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="InvalidScan"):
        history.restore(latest)
    assert not (tmp_path / "islands").exists()


@pytest.mark.parametrize('width', [96, 141, 624, 1536])
def test_south_evidence_keeps_pixel_identity_and_detects_mixed_slots(tmp_path: Path, width):
    import json

    history = ScanHistory(tmp_path / "islands")
    pixels = np.full((54, width, 3), 47, np.uint8)
    band = np.random.default_rng(width).integers(0, 255, (8, width, 3), dtype=np.uint8)
    source = StitchedPanorama(pixels, {"stitch_mode": "planar_grid"}, None, south=band)
    key = history.remember(source, pixels, "test", "test")
    restored, _, _, _ = history.restore(key)
    np.testing.assert_array_equal(restored.image, pixels)
    np.testing.assert_array_equal(restored.south, band)
    slot = tmp_path / "scan-history" / "0.json"
    data = json.loads(slot.read_text("utf8"))
    data["south"] = None
    slot.write_text(json.dumps(data), "utf8")
    with pytest.raises(ValueError, match="InvalidScan"):
        history.restore(key)
