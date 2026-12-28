"""The UI and unattended tasks share a local, revocable terrain permission."""
from pathlib import Path
import shutil
from unittest.mock import Mock

import pytest

from maapetit.agent.action._island_flat import attach_terrain_from_meta
from maapetit.agent.action.island_map import _probe_game_cache_world, run_island_map_init
from maapetit.agent.action.island_workspace import handle
from maapetit.agent.navigation.cache_access import CacheAccess
from maapetit.agent.navigation.game_cache_map import select_cache_set
from maapetit.agent.navigation.scan_history import ScanHistory, ScanSettings


@pytest.fixture
def discovery(monkeypatch):
    spy = Mock(return_value=[])
    monkeypatch.setattr("maapetit.agent.navigation.cache_access.discover_game_cache", spy)
    return spy


@pytest.mark.parametrize("decision", ["ask", "denied"])
def test_all_workflows_block_discovery_until_allowed(tmp_path: Path, discovery, decision):
    islands = tmp_path / "islands"
    if decision != "ask":
        handle(islands, {"action": "cacheAccess", "decision": decision})
    access = CacheAccess(islands)
    assert access.status() == decision
    assert handle(islands, {"action": "list", "decision": "allowed"})["snapshots"] == []
    assert handle(islands, {"action": "save", "settings": {"preset": "dense", "cacheAccess": "allowed"}})["cacheAccess"] == decision
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        handle(islands, {"action": "register", "settings": {}, "id": "absent"})
    with pytest.raises(ValueError, match="CacheAccessRequired"):
        ScanHistory(islands).save(ScanSettings(snapshot="manual"))
    assert select_cache_set("override", access=access) is None
    assert _probe_game_cache_world(Mock(), access, {}, "override", "manual") == (None, None)
    assert not attach_terrain_from_meta(Mock(), Mock(), {"game_cache": {"root": "override"}}, islands=islands)
    for source in ("game_cache", "flat_cache"):
        result = run_island_map_init(Mock(), cache_root=islands, map_source=source, game_cache_root="override")
        assert not result.succeeded and result.reason == "CacheAccessRequired"
    discovery.assert_not_called()


def test_consent_is_local_and_revocation_applies_to_running_scan(tmp_path: Path, discovery):
    islands = tmp_path / "islands"
    scan = ScanHistory(islands)
    access = CacheAccess(islands)
    assert handle(islands, {"action": "cacheAccess"}) == {"cacheAccess": "ask"}
    assert handle(islands, {"action": "cacheAccess", "decision": "allowed"}) == {"cacheAccess": "allowed"}
    discovery.assert_not_called()
    assert handle(islands, {"action": "list"})["cacheAccess"] == "allowed"
    discovery.assert_called_once_with(None)
    copy = tmp_path / "copy"
    shutil.copytree(tmp_path / "runtime", copy / "runtime")
    assert CacheAccess(copy / "islands").status() == "ask"
    assert handle(islands, {"action": "cacheAccess", "decision": "denied"}) == {"cacheAccess": "denied"}
    assert scan.catalog()["snapshots"] == []
    assert _probe_game_cache_world(Mock(), access, {}, None) == (None, None)
    discovery.assert_called_once()


def test_invalid_permission_is_not_a_grant(tmp_path: Path, discovery):
    islands = tmp_path / "islands"
    for invalid in [None, True, 1, "true", "ask", ["allowed"]]:
        with pytest.raises(ValueError, match="InvalidCacheAccess"):
            handle(islands, {"action": "cacheAccess", "decision": invalid})
    access = CacheAccess(islands)
    access.decide("allowed")
    (tmp_path / "runtime/island-cache-access.json").write_text("{", encoding="utf-8")
    assert access.status() == "ask" and not access.discover(None)
    discovery.assert_not_called()
