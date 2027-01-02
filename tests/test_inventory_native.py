"""Exercise the installed ABI with real domain operations and isolated accounts."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from maapetit.agent.cooking import record
from maapetit.agent.shared.inventory import Inventory, InventoryError, Observation, stock_time
from maapetit.agent.shared.inventory_native import Snapshot, library_path

FISH = "41002"
STOCK = {"items": {FISH: [6, 4, 0]}, "source": "scan", "updated_at": None,
         "calibrated_us": {FISH: [200, 0, 0]}}


def test_preview_and_locked_snapshot_use_identical_decisions_without_sharing_state():
    preview = Inventory.parse(STOCK)
    write = Inventory.load(STOCK, {}, track=True)
    for snapshot in (preview, write):
        receipt = Observation({FISH: (110, 130)}, 300)
        snapshot.apply("used", {FISH: {1: 3, 2: 2}}, observation=receipt)
        assert receipt.result.done == {FISH: 2}
        assert receipt.result.covered == {FISH}
        assert snapshot.section()["items"] == {FISH: [6, 2, 0]}
    assert preview == write
    assert write.commit(400) == {"section": preview.section(), "changed": {FISH: [2]}, "adjusted_us": {FISH: [0, 400, 0]}}
    assert Inventory.parse(STOCK).standing(FISH) == 10
    with pytest.raises(InventoryError):
        preview.commit(400)


def test_no_two_moments_are_the_same_however_coarse_the_clock_of_python_is(monkeypatch):
    monkeypatch.setattr(time, "time_ns", lambda: 1)
    monkeypatch.setattr(time, "time", lambda: 0.0)
    told = [stock_time() for _ in range(1000)]
    assert told == sorted(set(told))
    # What was read at one moment and used at the next is taken off, not put up for review.
    stock = Inventory.parse({**STOCK, "calibrated_us": {FISH: [told[-1], 0, 0]}})
    receipt = Observation({FISH: (stock_time(), stock_time())}, stock_time())
    stock.apply("used", {FISH: {1: 2}}, observation=receipt)
    assert receipt.result.done == {FISH: 2} and not receipt.result.review


def test_unseen_levels_are_not_marked_changed_and_repeated_preview_cannot_write():
    stock = Inventory.load(None, {}, track=True)
    assert stock.commit(1) is None
    stock.enter(FISH, {1: 3, 3: 7}, "now")
    changes = stock.commit(200)
    assert changes is not None and changes["changed"] == {FISH: [1, 3]}
    assert changes["adjusted_us"] == {FISH: [200, 0, 200]}
    with pytest.raises(TypeError):
        copy.copy(Snapshot())


def test_bad_native_request_is_refused_and_the_next_request_still_works():
    snapshot = Snapshot()
    for command in ["unknown", "commit", "bad\x00request"]:
        with pytest.raises(InventoryError):
            snapshot.call(command)
    assert snapshot.call("has_numbers") is False
    with pytest.raises(InventoryError):
        Inventory.load(STOCK, {"adjusted_us": {FISH: [1]}}, track=True)


def test_a_confirmed_round_is_visible_before_the_next_one_and_only_in_its_account(tmp_path):
    first, second = "CN:500000001", "CN:500000002"
    for key in (first, second):
        record.merge_inventory_levels(key, {FISH: {1: 6, 2: 4}}, root=tmp_path)
    record.consume_inventory(first, {FISH: {1: 3}}, root=tmp_path)
    assert record.read_inventory(first, tmp_path).standing(FISH) == 7
    record.consume_inventory(first, {FISH: {2: 2}}, root=tmp_path)
    assert record.read_inventory(first, tmp_path).standing(FISH) == 5
    assert record.read_inventory(second, tmp_path).standing(FISH) == 10


def test_packaged_library_can_be_loaded_without_the_source_tree_or_a_running_host(tmp_path):
    # Only the Python binding and the compiled library are present in this directory.
    package = tmp_path / "模拟安装"
    package.mkdir()
    source = Path(__file__).resolve().parents[1] / "src/maapetit/agent/shared"
    shutil.copy2(source / "inventory_native.py", package)
    dll = library_path()
    copied = package / dll.name
    shutil.copy2(dll, copied)
    script = """import os, sys
sys.path.insert(0, sys.argv[1])
os.environ['MAAPETIT_PUBLISH_HOST'] = sys.argv[1] + '/MaaPetit'
from inventory_native import Snapshot
s = Snapshot()
s.call('load', section={'items':{'41002':[3,0,0]}}, balances={}, track=True)
print(s.call('query', id='41002')['standing'])
"""
    run = [sys.executable, "-I", "-c", script, str(package)]
    result = subprocess.run(run, cwd=tmp_path, capture_output=True, check=True)
    assert json.loads(result.stdout) == 3
    copied.rename(package / "absent")
    failure = subprocess.run(run, cwd=tmp_path, capture_output=True)
    assert failure.returncode and b"InventoryError" in failure.stderr
