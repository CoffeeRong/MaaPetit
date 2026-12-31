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
    assert not terrain_evidence(image, terrain, cell, allow_local=False)["confirmed"]
    # Deliberately contradict a whole part of the only populated quadrant.
    other = colors.copy()
    col = cols//4 if mirrored else 3*cols//4
    other[:, :col] = np.roll(colors, (3, -3), axis=(0, 1))[:, :col]
    damaged = cv2.resize(other, (cols*cell, rows*cell), interpolation=cv2.INTER_NEAREST)
    assert not terrain_evidence(cv2.cvtColor(damaged, cv2.COLOR_GRAY2BGR), terrain, cell)["confirmed"]


@pytest.mark.parametrize("kind", ["ridge", "post", "rectangle", "line", "repeats", "void"])
def test_a_single_feature_or_periodic_rows_are_not_an_island_fingerprint(kind):
    levels = np.zeros((152, 192), np.float32)
    if kind == "ridge":
        levels[15:18, 105:185] = 1.2
    elif kind == "post":
        levels[18:31, 112:125] = 1.2
    elif kind == "rectangle":
        levels[19:57, 120:180] = 1.2
    elif kind == "line":
        levels[:, 161:] = 1.2
    elif kind == "repeats":
        levels[12:72, 105:177] = (np.indices((60, 72)).sum(axis=0)//6 % 2)*1.2
    else:
        levels[:] = np.nan
    pixels = np.where(levels > .5, 206, 53).astype(np.uint8)
    frame = cv2.resize(pixels, (192*8, 152*8), interpolation=cv2.INTER_NEAREST)
    assert not terrain_evidence(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR), levels, 8)["confirmed"]


@pytest.mark.parametrize("rotations", range(4))
def test_strong_parallel_faces_cannot_overrule_a_displaced_long_face(rotations):
    heights = np.zeros((156, 180), np.float32)
    for y in range(14, 70, 8):
        heights[y:y+3, 14:67] = 1.2
    heights[27:55, 66:70] = 1.2
    image = np.where(heights > .5, 217, 45).astype(np.uint8)
    heights = np.rot90(heights, rotations).copy()

    def proof(pixels):
        gray = cv2.resize(np.rot90(pixels, rotations), None, fx=9., fy=9., interpolation=cv2.INTER_NEAREST)
        return terrain_evidence(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), heights, 9)

    assert proof(image)["confirmed"]
    image[38:46] = np.roll(image[38:46], 3, axis=0)
    assert not proof(image)["confirmed"]


@pytest.mark.parametrize("width", [4, 6, 9])
@pytest.mark.parametrize("axis", [0, 1])
def test_an_independent_short_ledge_can_disprove_an_apparent_periodic_match(width, axis):
    levels = np.zeros((168, 180), np.float32)
    levels[10:14, 16:16+width] = 1.2
    for row in range(24, 78, 7):
        levels[row:row+2, 20:67] = 1.2
    levels[31:69, 67:72] = 1.2
    if axis:
        levels = levels.T.copy()
    pixels = (55 + levels*120).astype(np.uint8)

    def confirmed(image):
        gray = cv2.resize(image, None, fx=8., fy=8., interpolation=cv2.INTER_NEAREST)
        return terrain_evidence(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), levels, 8)["confirmed"]

    assert confirmed(pixels)
    patch = pixels[:19] if axis == 0 else pixels[:, :19]
    patch[:] = np.roll(patch, 2, axis=axis)
    assert not confirmed(pixels)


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
        chosen = history.choose_snapshot(new, first)
        assert not any(s.get("addedCostLayer") for s in chosen["snapshots"])
        assert history.settings() == replace(settings, snapshot=new)
        assert not any(s.get("addedCostLayer") for s in history.catalog()["snapshots"])
        with pytest.raises(ValueError, match="SnapshotChanged"):
            history.choose_snapshot("", first)
    permission.decide("denied")
    assert history.catalog()["snapshots"] == []
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        history.settings_for_scan(None)


@pytest.mark.parametrize("update", ["user", "scene_map", "nav", "base", "additional"])
def test_versions_describe_a_single_verified_read_without_changing_the_legacy_stamp(tmp_path, monkeypatch, update):
    from hashlib import sha256
    from pathlib import Path

    permission = access.CacheAccess(tmp_path / "islands")
    permission.decide("allowed")
    files = {k: tmp_path / k for k in ("nav", "Beach", "OpenArea", "new")}
    for name, p in files.items():
        p.write_bytes(name.encode())
    first = GameCacheSet(tmp_path, "alice", 2, 4, files["nav"], {"Beach": files["Beach"]})
    choices = [first]
    monkeypatch.setattr(access, "discover_game_cache", lambda _: choices)
    stamp = sha256(b"terrain-v2\x00alice\x002\x004\x00nav\x003\x00navBeach\x005\x00Beach").hexdigest()[:24]
    selection = permission.select(None, stamp)
    versions = selection.versions()
    assert versions["snapshot"] == stamp
    choices[:] = [dict(
        user=replace(first, uid="bob"), scene_map=replace(first, map_id=88),
        nav=replace(first, nav_path=files["new"]), base=replace(first, btid_paths={"Beach": files["new"]}),
        additional=replace(first, btid_paths=dict(first.btid_paths, OpenArea=files["OpenArea"])),
    )[update]]
    stamp2 = access.fingerprint(choices[0])
    reads = []
    original = Path.open

    def observed(path, *a, **kw):
        if path in files.values():
            reads.append(path)
        return original(path, *a, **kw)

    monkeypatch.setattr(Path, "open", observed)
    fresh = permission.select(None, stamp2).versions()
    assert len(reads) == len(set(reads)) == 2 + int(update == "additional")
    assert fresh["snapshot"] != versions["snapshot"] and fresh["content"] != versions["content"]
    assert (fresh["source_version"] != versions["source_version"]) == (update in {"user", "scene_map"})
    assert (fresh["navigation_version"] != versions["navigation_version"]) == (update == "nav")
    assert (fresh["layer_version"] != versions["layer_version"]) == (update in {"base", "additional"})
    assert "alice" not in json.dumps(versions)
    with pytest.raises(ValueError, match="SnapshotChanged"):
        selection.verify()
