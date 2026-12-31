"""A local cache is a candidate. A shoreline and an account number are insufficient."""
from dataclasses import replace
import json

import cv2
import numpy as np
import pytest

from maapetit.agent.navigation import cache_access as access
from maapetit.agent.navigation.game_cache import GameCacheSet
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings
from maapetit.agent.navigation.terrain_evidence import terrain_evidence


@pytest.mark.parametrize("mirrored", [True, False])
@pytest.mark.parametrize("cell", [6, 10, 17])
def test_several_independent_cliff_faces_can_occupy_a_single_quadrant(mirrored, cell):
    rows, cols = 150, 196
    terrain = np.zeros((rows, cols), np.float32)
    terrain[11:59, 109:181] = 1.2
    terrain[25:37, 99:120] = 1.2
    terrain[40:56, 109:131] = 0.
    terrain[20:48, 138:174] = 2.4
    terrain[29:36, 152:169] = 3.6
    if mirrored:
        terrain = np.fliplr(terrain).copy()
    colors = (terrain*47+49).astype(np.uint8)
    image = cv2.resize(colors, (cols*cell, rows*cell), interpolation=cv2.INTER_NEAREST)
    image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    for variant in (image, cv2.convertScaleAbs(image, alpha=.67, beta=16)):
        assert terrain_evidence(variant, terrain, cell)["confirmed"]
    for wrong in (np.roll(terrain, 4, axis=1), np.roll(terrain, -4, axis=0),
                  np.flipud(terrain), np.fliplr(terrain)):
        assert not terrain_evidence(image, wrong, cell)["confirmed"]
    # Deliberately contradict a whole part of the only populated quadrant.
    other = colors.copy()
    col = cols//4 if mirrored else 3*cols//4
    other[:, :col] = np.roll(colors, (3, -3), axis=(0, 1))[:, :col]
    damaged = cv2.resize(other, (cols*cell, rows*cell), interpolation=cv2.INTER_NEAREST)
    assert not terrain_evidence(cv2.cvtColor(damaged, cv2.COLOR_GRAY2BGR), terrain, cell)["confirmed"]


@pytest.mark.parametrize("kind", ["ridge", "post", "line", "repeats", "void"])
def test_a_single_feature_or_periodic_rows_are_not_an_island_fingerprint(kind):
    levels = np.zeros((152, 192), np.float32)
    if kind == "ridge":
        levels[15:18, 105:185] = 1.2
    elif kind == "post":
        levels[18:31, 112:125] = 1.2
    elif kind == "line":
        levels[:, 161:] = 1.2
    elif kind == "repeats":
        levels[12:72, 105:177] = (np.indices((60, 72)).sum(axis=0)//6 % 2)*1.2
    else:
        levels[:] = np.nan
    pixels = np.where(levels > .5, 206, 53).astype(np.uint8)
    frame = cv2.resize(pixels, (192*8, 152*8), interpolation=cv2.INTER_NEAREST)
    assert not terrain_evidence(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR), levels, 8)["confirmed"]


@pytest.mark.parametrize("change", ["layer", "user", "map", "nav", "cliff", "removed", "unknown"])
@pytest.mark.parametrize("swap", [False, True])
def test_an_extra_cost_layer_can_explain_expiry_but_never_rebind(tmp_path, monkeypatch, change, swap):
    root = tmp_path / "islands"
    permission = access.CacheAccess(root)
    permission.decide("allowed")
    history = ScanHistory(root)
    files = {k: tmp_path / k for k in ("nav", "Beach", "Cliff", "SeaCatchingArea", "OpenArea", "other")}
    for name, path in files.items():
        path.write_bytes(name.encode()*13)
    terrain = {k: files[k] for k in ("SeaCatchingArea", "Beach", "Cliff")}
    origin = GameCacheSet(tmp_path, "private-user", 2, 11, files["nav"], terrain)
    outsider = replace(origin, uid="private-other")
    candidates = [origin]
    monkeypatch.setattr(access, "discover_game_cache", lambda _: candidates)
    first = access.fingerprint(origin)
    settings = ScanSettings(preset="custom", snapshot=first, settle=374)
    history.save(settings)
    assert not history.catalog()["snapshots"][0].get("addedCostLayer")
    extra = dict(terrain, OpenArea=files["OpenArea"])
    updated = replace(origin, btid_paths=extra)
    if change == "user":
        updated = replace(updated, uid="private-third")
    if change == "map":
        updated = replace(updated, map_id=92)
    if change == "cliff":
        extra["Cliff"] = files["other"]
    if change == "nav":
        updated = replace(updated, nav_path=files["other"])
    if change == "removed":
        del extra["Beach"]
    if change == "unknown":
        extra["other"] = files["other"]
    candidates[:] = [outsider, updated] if swap else [updated, outsider]
    new = access.fingerprint(updated)
    assert new != first
    result = history.catalog()
    assert "private-" not in json.dumps(result)
    assert [s["id"] for s in result["snapshots"] if s.get("addedCostLayer")] == ([new] if change == "layer" else [])
    with pytest.raises(ValueError, match="SnapshotChanged"):
        history.settings_for_scan(None)
    assert history.settings() == settings
    if change == "layer":
        history.choose_snapshot(new, first)
        assert history.settings() == replace(settings, snapshot=new)
        assert not any(s.get("addedCostLayer") for s in history.catalog()["snapshots"])
        with pytest.raises(ValueError, match="SnapshotChanged"):
            history.choose_snapshot("", first)
    permission.decide("denied")
    assert history.catalog()["snapshots"] == []
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        history.settings_for_scan(None)
