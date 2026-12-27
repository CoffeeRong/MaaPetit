"""An image with no trusted coordinates must never become an island."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from maapetit.agent.action import island_map as action
from maapetit.agent.navigation.island_cache import IslandCacheStore, default_overrides
from maapetit.agent.navigation.map_objects import MapObjectResult
from maapetit.agent.navigation.map_panorama import StitchedPanorama
from maapetit.agent.navigation.scan_registration import ScanRegistrationError


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_unregistered_scan_only_writes_a_preview(tmp_path, existing, missing):
    store = IslandCacheStore(tmp_path)
    messages = []
    runtime = SimpleNamespace(log=messages.append)
    sid = "island"
    if existing:
        store.save_pano(sid, np.full((360, 400, 3), 119, np.uint8))
        store.save_meta(sid, {"island_id": sid, "map_revision": "trusted"})
        store.save_overrides(sid, {**default_overrides(), "map_pins": [{"x": 80, "y": 50, "name": "home"}]})
    original = {p: p.read_bytes() for p in store.island_dir(sid).glob("*")}
    image = np.full((360, 400, 3), (143, 220, 229), np.uint8)
    meta = {"stitch_mode": "planar_grid", "scale": 1., "zoom": "max", "already_cropped_valid": True}
    beach = np.zeros((48, 54), bool)
    beach[4:42, 4:10] = True
    world = SimpleNamespace(layers={"Beach": SimpleNamespace(mask=beach)}, nav=SimpleNamespace(height=beach * 1.))
    detector = SimpleNamespace(detect=lambda *_args, **_kwargs: MapObjectResult())
    with pytest.raises(ScanRegistrationError) as caught:
        action._assemble_island_scan(
            runtime, store=store, island_id=sid, source=StitchedPanorama(image, meta, None),
            detector=detector, resolution_px=6, cache_world=world, chosen_cache=None if missing else object(),
            rect_cfg=action.RectifyConfig(), h_rect=np.eye(3), preserve=existing,
        )
    reason = "TerrainUnavailable" if missing else "ShorelineMismatch"
    assert str(caught.value) == reason
    result = action._scan_rejected(runtime, store, sid, "home", reason, None, preview=image)
    assert not result.succeeded and result.reason == reason
    assert store.list_island_ids() == ([sid] if existing else [])
    assert {p: p.read_bytes() for p in store.island_dir(sid).glob("*")} == original
    preview = tmp_path / "unregistered-preview.png"
    np.testing.assert_array_equal(cv2.imdecode(np.fromfile(preview, np.uint8), 1), image)
    assert store.load_grid("unregistered-preview") is None
    assert store.load_meta("unregistered-preview") is None
    assert not store.island_dir("unregistered-preview").exists()
    store.update_scan_preview(None)
    assert not preview.exists()


def test_preview_io_error_preserves_the_underlying_failure(tmp_path, monkeypatch):
    store = IslandCacheStore(tmp_path)
    messages = []
    runtime = SimpleNamespace(log=messages.append)

    def fail(_image):
        raise OSError("disk full")

    monkeypatch.setattr(store, "update_scan_preview", fail)
    result = action._scan_rejected(runtime, store, "home", "home", "CoastClipped", None,
                                   preview=np.zeros((50, 50, 3), np.uint8))
    assert result.reason == "CoastClipped"
    assert any("disk full" in m for m in messages) and not store.list_island_ids()
