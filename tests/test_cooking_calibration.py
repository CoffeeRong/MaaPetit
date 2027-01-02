"""Late kitchen writes, real account files in a temporary directory, no game or desktop."""
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from maapetit.agent.cooking import record
from maapetit.agent.cooking.dish.l4.account import Account, Spending
from maapetit.agent.cooking.owed import Owed, StockChange
from maapetit.agent.cooking.stock import ledger
from maapetit.agent.cooking.stock.units import Used
from maapetit.agent.layers.l3.coverage import Whole
from maapetit.agent.shared import account_files
from maapetit.agent.shared.backpack_record import backpack_path
from maapetit.agent.shared.inventory import Inventory, InventoryError
from tests.backpack_file import put_section, put_stock
from tests.cooking_stock_parts import survey

FIRST, OTHER = "CN:100000001", "CN:200000002"
FISH = "41002"
SAMPLE = json.loads((Path(__file__).parent / "fixtures/cooking/calibrated_stock.json").read_text(encoding="utf-8"))


def change(how, levels, window=(100, 150), material=FISH):
    return StockChange(how, {material: levels}, {material: "草鱼"}, {material: window})


@pytest.fixture
def stock(tmp_path, monkeypatch):
    monkeypatch.setattr(account_files, "_root", lambda root=None: tmp_path)
    put_section(None, FIRST, "ingredients", SAMPLE, SAMPLE["updated_at"])
    return record.read_inventory(FIRST)


@pytest.mark.parametrize("how", ["read", "used", "maybe"])
def test_older_changes_are_covered_but_a_new_round_still_counts(stock, how):
    assert stock.section() == SAMPLE
    owed, log = Owed(), []
    old = change(how, {1: 9 if how == "read" else 3})
    owed.add(old)
    owed.add(change("used", {1: 1}, (201, 202)))
    owed.reckon(stock)
    assert stock.standing(FISH) == 9 and not old.written
    owed.write(FIRST, log.append)
    owed.write(FIRST, log.append)
    saved = record.read_inventory(FIRST)
    assert saved == stock and saved.section()["items"][FISH] == [5, 4, 0]
    assert saved.calibrated_us == SAMPLE["calibrated_us"] and not old.written
    assert log[-1].endswith("草鱼 1 个。")
    assert set(json.loads(backpack_path(FIRST).read_text(encoding="utf-8"))["touched"][FISH]) == {"1"}


@pytest.mark.parametrize("stars,window", [(0, (100, 150)), (1, (200, 210)), (1, (150, 200)),
                                           (1, (180, 220)), (1, (230, 210))])
def test_an_uncertain_level_or_overlap_keeps_the_balance_and_asks_for_review(stock, stars, window):
    owed, log = Owed(), []
    owed.add(change("used", {stars: 3}, window))
    owed.reckon(stock)
    assert stock.section() == SAMPLE
    owed.write(FIRST, log.append)
    assert record.read_inventory(FIRST).section() == SAMPLE
    assert len(log) == 1 and "请核对" in log[0]


def test_only_the_level_not_recounted_is_spent_and_reported(stock):
    owed, log = Owed(), []
    spent = change("used", {1: 3, 2: 2})
    owed.add(spent)
    owed.write(FIRST, log.append)
    assert record.read_inventory(FIRST).section()["items"][FISH] == [6, 2, 0]
    assert spent.written == {"草鱼": 2} and log[-1].endswith("草鱼 2 个。")


def test_removal_survives_unrelated_writes_and_cannot_be_undone_by_a_late_survey(stock):
    record.consume_inventory(FIRST, {FISH: {2: 1}})
    owed, log = Owed(), []
    owed.add(change("read", {0: 12}, material="30161"))
    owed.write(FIRST, log.append)
    assert "30161" not in record.read_inventory(FIRST).numbers
    owed.add(change("read", {0: 8}, (201, 220), "30161"))
    owed.write(FIRST, log.append)
    assert record.read_inventory(FIRST).standing("30161") == 8


def test_final_write_rechecks_account_after_estimate_and_failed_attempt(stock, monkeypatch):
    owed, log = Owed(), []
    pending = change("used", {1: 3}, (220, 230))
    owed.add(pending)
    owed.reckon(stock)
    assert stock.section()["items"][FISH][0] == 3
    with monkeypatch.context() as fault:
        def refuse(*args, **kwargs):
            raise record.CookingRecordError("busy")

        fault.setattr(record, "write_section", refuse)
        with pytest.raises(record.CookingRecordError):
            owed.write(FIRST, log.append)
    assert owed and not pending.written and not log
    put_section(None, FIRST, "ingredients", {**SAMPLE, "items": {FISH: [8, 4, 0]},
                                            "calibrated_us": {FISH: [250, 0, 0]}}, SAMPLE["updated_at"])
    owed.write(FIRST, log.append)
    assert not owed and not pending.written
    assert record.read_inventory(FIRST).section()["items"][FISH][0] == 8


def test_a_late_uid_uses_the_destination_accounts_calibration(stock):
    put_stock(OTHER, {FISH: [9, 0, 0]})
    owed, log = Owed(), []
    owed.add(change("used", {1: 3}))
    owed.reckon(stock)
    assert stock.standing(FISH) == 10
    owed.write(OTHER, log.append)
    assert record.read_inventory(OTHER).standing(FISH) == 6
    assert record.read_inventory(FIRST).section() == SAMPLE


def test_a_later_delta_blocks_an_old_picker_read_but_not_a_separate_debit(stock):
    path = backpack_path(FIRST)
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["sections"]["balances"] = {"adjusted_us": {FISH: [350, 0, 0]}}
    path.write_text(json.dumps(saved), encoding="utf-8")
    owed = Owed()
    owed.add(change("read", {1: 12, 2: 7}, (300, 320)))
    owed.add(change("used", {1: 2}, (330, 340)))
    owed.write(FIRST, lambda _: None)
    updated = record.read_inventory(FIRST)
    assert updated.section()["items"][FISH] == [4, 7, 0]
    assert updated.calibrated_us[FISH] == [200, 320, 0]
    assert updated.adjusted_us[FISH][0] >= 350


def test_the_time_of_the_read_and_click_survives_the_first_round(stock, monkeypatch):
    said = []
    account = Account(SimpleNamespace(account_key=lambda: FIRST, log=said.append))  # type: ignore[arg-type]
    clock = iter([150, 240, 250, 265])
    monkeypatch.setattr(ledger, "stock_time", lambda: next(clock))
    with account, Spending(account, said.append, "这道菜") as spend:
        account.stock.starting()
        early = replace(survey("草鱼", (1, 0, 9)), observed=(100, 110))
        account.saw({"草鱼": Whole(early)}, said.append)
        assert account.stock.shown("草鱼") is None
        spend.take([Used("草鱼", 0, 1, 3), Used("草鱼", 0, 2, 2)])
        account.stock.starting()
        spend.take([Used("草鱼", 0, 1, 1)])
    assert record.read_inventory(FIRST).section()["items"][FISH] == [5, 2, 0]
    assert any("请核对" in line for line in said)
    assert said[-1].endswith("草鱼 3 个。")


@pytest.mark.parametrize("bad", [{"41002": [3]}, {"41002": [0, 0, -1]}, {"x": [0, 0, 1]}, {"41002": [True, 0, 0]}])
def test_broken_calibration_is_not_silently_lost(bad):
    with pytest.raises(InventoryError):
        Inventory.parse({**SAMPLE, "calibrated_us": bad})


def test_a_recount_invalidates_a_previously_committed_picker_list(stock):
    saved = Inventory.parse({**SAMPLE, "calibrated_us": {}})
    seen = ledger.Ledger(lambda: saved)
    seen.saw({"草鱼": replace(survey("草鱼", (1, 0, 9)), observed=(100, 110))})
    assert not seen.unread({"草鱼"})
    saved.note_balance(FISH, [1], 110)
    assert not seen.unread({"草鱼"})
    saved = stock
    assert seen.unread({"草鱼"}) == {"草鱼"}


def test_unknown_stars_do_not_block_a_later_known_deduction_or_switch_levels(stock):
    owed, log = Owed(), []
    owed.add(change("used", {0: 3, 2: 1}))
    owed.write(FIRST, log.append)
    assert record.read_inventory(FIRST).section()["items"][FISH] == [6, 3, 0]
    assert any("请核对" in line for line in log)
    assert log[-1].endswith("草鱼 1 个。")
