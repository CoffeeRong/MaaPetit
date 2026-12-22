"""自动做菜 with several ingredients chosen for a slot (``l4.cooking_rotation``): the real stove and
slot macros over the slot list of ``test_cooking_auto_cook_next.FakeKitchen``."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from maapetit.agent.next.l3 import Reserve, SlotChoice
from maapetit.agent.next.l3.cooking_budget import slots_out
from maapetit.agent.next.l4.cooking_auto_cook import (
    DISH_DONE,
    Account,
    PlanEntry,
    Recipes,
    Settings,
    _cook_entry,
    log_reserve,
    outcome,
    parse_plan,
)
from maapetit.agent.next.l4.cooking_rotation import MAX_MISSES, Rotation, enough, listed
from maapetit.agent.next.l4.cooking_unlock import UnlockData
from maapetit.agent.task_control import TaskStopped
from tests import test_cooking_auto_cook_next as kitchen_tests

BLUE, SALMON, PERCH = "蓝带荷包鱼", "鲑鱼", "黄脚立"
AT = {BLUE: kitchen_tests.ChooseIngredientTest.BLUE, SALMON: kitchen_tests.ChooseIngredientTest.SALMON1,
      PERCH: kitchen_tests.ChooseIngredientTest.PERCH}
FakeKitchen, KitchenMacros = kitchen_tests.FakeKitchen, kitchen_tests.KitchenMacros


class CookRotatingTest(unittest.TestCase):
    RECIPES = Recipes({"鱼汤": "simple"}, {"鱼汤": [[BLUE, SALMON, PERCH, "金鱼"], [PERCH, SALMON, BLUE]]},
                      quality={BLUE: 0, SALMON: 0, PERCH: 0, "金鱼": 3},
                      tags={name: ("any_fish",) for name in (BLUE, SALMON, PERCH, "金鱼")})

    def kitchen(self, *, blue=20, salmon=7, perch=40):
        stock = {BLUE: blue, SALMON: salmon, PERCH: perch}
        return FakeKitchen({AT[name]: (name, 1, 0, count) for name, count in stock.items() if count},
                           [AT[BLUE]] * (5 if blue else 0), [AT[PERCH]] * 5)

    def cook(self, kitchen, chosen, portions, *, keep=None, units=None, max_quality="blue"):
        """``chosen``: slot → names; ``units``: what the inventory record says (left out: no record)."""
        macros = KitchenMacros(kitchen)
        keep = keep or {}
        slots = self.RECIPES.slots["鱼汤"]
        choices = tuple(self.RECIPES._choice(index, names[0], tuple(slots[index]), keep, tuple(names[1:]))
                        for index, names in chosen.items())

        def known(name, *_):
            count = (units or {}).get(name)
            return count if isinstance(count, tuple) else (count or 0, count is not None)

        account = None if units is None else SimpleNamespace(units=known, consume=lambda used, log: [],
                                                             stock=lambda name, rank: units.get(name))
        progress = []
        settings = Settings(0, max_quality, True, False, None, True)
        run, asked, refused = _cook_entry(macros, settings, PlanEntry("鱼汤", portions, choices), self.RECIPES, keep,
                                          account, lambda run, target: progress.append((run.portions, target)), None)
        return run, refused, macros, progress

    def test_one_runs_out_and_the_next_round_uses_the_next(self):
        kitchen = self.kitchen(salmon=7)
        run, refused, macros, progress = self.cook(kitchen, {0: [SALMON, BLUE]}, 12)
        self.assertIsNone(refused)
        # 7 salmon make 5 + 2, never mixed with another fish; the 5 left to cook use the blue one.
        self.assertEqual((run.stop_reason, run.portions, macros.batches), ("portions_reached", 12, [5, 2, 5]))
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (0, 15))
        self.assertEqual(progress, [(5, 12), (7, 12), (12, 12)])

    def test_without_a_target_it_cooks_until_every_one_is_used_up(self):
        kitchen = self.kitchen(salmon=3, blue=4)
        run, refused, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 0)
        self.assertEqual((refused, run.stop_reason, macros.batches), (None, "ingredients_exhausted", [3, 4]))
        self.assertIn("选的食材都用完了", run.notes[-1])

    def test_a_target_beyond_all_of_them_is_cooked_as_far_as_they_go_without_a_record(self):
        run, refused, macros, _ = self.cook(self.kitchen(salmon=3, blue=4), {0: [SALMON, BLUE]}, 9)
        self.assertEqual((refused, run.stop_reason, run.portions), (None, "ingredients_exhausted", 7))

    def test_the_record_refuses_more_than_all_of_them_hold_before_touching_a_slot(self):
        kitchen = self.kitchen()
        run, refused, _, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 30, units={SALMON: 7, BLUE: 20})
        self.assertIn("一共只能用 27 个，不够做 30 份", refused)
        self.assertEqual((run.rounds, kitchen.clicks), (0, []))
        # An ingredient the record cannot tell of could make up for it: the list decides.
        _, refused, _, _ = self.cook(self.kitchen(), {0: [SALMON, BLUE]}, 30, units={SALMON: 7})
        self.assertIsNone(refused)

    def test_the_record_puts_the_larger_stock_first_and_what_it_lacks_last(self):
        kitchen = self.kitchen(salmon=7, blue=20)
        _, _, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 5, units={SALMON: 7, BLUE: 20})
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (7, 15))
        kitchen = self.kitchen(salmon=7, blue=20)
        self.cook(kitchen, {0: [BLUE, SALMON]}, 5, units={SALMON: 7, BLUE: 0})
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (2, 20))

    def test_one_the_list_does_not_have_is_passed_over(self):
        kitchen = self.kitchen(salmon=0, blue=6)
        run, refused, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 6)
        self.assertEqual((refused, run.stop_reason, macros.batches), (None, "portions_reached", [5, 1]))
        self.assertTrue(any("第 1 格：食材列表里没有找到「鲑鱼」" in text for text in kitchen.logs))
        run, refused, _, _ = self.cook(self.kitchen(salmon=0, blue=0), {0: [SALMON, BLUE]}, 6)
        self.assertEqual((refused, run.stop_reason, run.rounds), (None, "ingredient_choice_failed", 0))
        self.assertIn("都没有能用的", run.notes[-1])

    def test_a_reserve_of_one_of_them_is_left(self):
        kitchen = self.kitchen(salmon=7, blue=20)
        run, _, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 8, keep={SALMON: Reserve((0, 4, 0, 0))})
        self.assertEqual((run.portions, macros.batches), (8, [3, 5]))
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (4, 15))

    def test_slots_sharing_the_same_ones_split_the_odd_unit(self):
        kitchen = self.kitchen(salmon=3, blue=20)
        run, refused, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE], 1: [SALMON, BLUE]}, 4)
        # Both use salmon for 1 portion; the last salmon goes to slot 1 while slot 2 turns to blue.
        self.assertEqual((refused, run.stop_reason, run.portions), (None, "portions_reached", 4))
        self.assertEqual(macros.batches, [1, 1, 2])
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (0, 15))

    def test_ones_above_the_quality_range_are_left_out(self):
        kitchen = self.kitchen()
        run, refused, _, _ = self.cook(kitchen, {0: ["金鱼", SALMON]}, 5)
        self.assertEqual((refused, run.stop_reason), (None, "portions_reached"))
        self.assertTrue(any("「金鱼」超出「食材品质范围」" in text for text in kitchen.logs))
        _, refused, _, _ = self.cook(self.kitchen(), {0: ["金鱼", "金鱼"]}, 5)
        self.assertIn("超出「食材品质范围」", refused)

    def test_slots_that_share_one_leave_it_to_the_slot_that_has_no_other(self):
        """Self-review of #1408: 4 of each and 4 portions; both slots took the salmon and it stopped at 2."""
        for chosen, count in (({0: [SALMON, BLUE], 1: [SALMON]}, 4), ({0: [SALMON], 1: [SALMON, BLUE]}, 4),
                              ({0: [SALMON, BLUE], 1: [SALMON]}, 3), ({0: [BLUE, SALMON], 1: [SALMON, BLUE]}, 4)):
            for target in (count, 0):
                kitchen = self.kitchen(salmon=count, blue=count)
                run, refused, _, _ = self.cook(kitchen, chosen, target, units={SALMON: count, BLUE: count})
                with self.subTest(chosen=chosen, count=count, target=target):
                    self.assertEqual((refused, run.portions), (None, count))
                    self.assertEqual(run.stop_reason, "portions_reached" if target else "ingredients_exhausted")
                    self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (0, 0))

    def test_what_a_slot_may_take_first_is_only_held_back_as_far_as_it_must(self):
        # 6 salmon, 2 blue, 4 portions: salmon goes first (more of it), but only for 2 in both slots.
        kitchen = self.kitchen(salmon=6, blue=2)
        run, refused, macros, progress = self.cook(kitchen, {0: [SALMON, BLUE], 1: [SALMON]}, 4, units={SALMON: 6, BLUE: 2})
        self.assertEqual((refused, run.stop_reason, macros.batches), (None, "portions_reached", [2, 2]))
        self.assertEqual(progress, [(2, 4), (4, 4)])

    def test_the_last_odd_unit_goes_to_the_slot_that_has_no_other(self):
        # No record: both take salmon until one is left, then slot 1 turns to the blue one.
        kitchen = self.kitchen(salmon=3, blue=20)
        run, refused, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE], 1: [SALMON]}, 0)
        self.assertEqual((refused, run.stop_reason, macros.batches), (None, "ingredients_exhausted", [1, 1]))
        self.assertEqual((kitchen.stacks[AT[SALMON]][3], kitchen.stacks[AT[BLUE]][3]), (0, 19))

    def test_a_record_with_stacks_left_unread_never_refuses(self):
        # Review of #1408: 7 are known, but a stack the scan could not read may be more of them.
        run, refused, _, _ = self.cook(self.kitchen(), {0: [SALMON, BLUE]}, 12, units={SALMON: (7, False), BLUE: 0})
        self.assertEqual((refused, run.portions), (None, 12))

    def test_a_slot_taken_over_for_its_reserve_ends_the_dish_when_it_runs_out(self):
        """Review of #1408: the slot has no other ingredient to turn to; it raised KeyError."""
        keep = {PERCH: Reserve((0, 34, 0, 0))}
        for units in (None, {SALMON: 7, BLUE: 20, PERCH: 6}):
            kitchen = self.kitchen()
            run, refused, macros, _ = self.cook(kitchen, {0: [SALMON, BLUE]}, 0, keep=keep, units=units)
            with self.subTest(units=units):
                self.assertEqual((refused, run.stop_reason, run.portions), (None, "ingredients_exhausted", 6))
                self.assertEqual(kitchen.stacks[AT[PERCH]][3], 34)
                self.assertIn("第 2 格接管后只用「黄脚立」，它没有可以用的了", run.notes[-1])
        keep = {PERCH: Reserve((0, 40, 0, 0))}
        run, refused, _, _ = self.cook(self.kitchen(), {0: [SALMON, BLUE]}, 9, keep=keep)
        self.assertEqual((refused, run.stop_reason, run.rounds), (None, "ingredient_choice_failed", 0))
        _, refused, _, _ = self.cook(self.kitchen(), {0: [SALMON, BLUE]}, 9, keep=keep, units={SALMON: 7, BLUE: 20, PERCH: 0})
        self.assertIn("一共只能用 0 个，不够做 9 份", refused)

    def test_a_slot_taken_over_counts_for_what_the_others_may_take(self):
        # The game put perch in slot 2 and 6 of it may be used: slot 1 leaves them to it.
        kitchen = self.kitchen(blue=6, salmon=0)
        run, refused, _, _ = self.cook(kitchen, {0: [PERCH, BLUE]}, 6, keep={PERCH: Reserve((0, 34, 0, 0))},
                                       units={BLUE: 6, PERCH: 6})
        self.assertEqual((refused, run.stop_reason, run.portions), (None, "portions_reached", 6))
        self.assertEqual((kitchen.stacks[AT[PERCH]][3], kitchen.stacks[AT[BLUE]][3]), (34, 0))

    def test_a_dish_held_short_of_its_portions_by_a_reserve_says_so(self):
        # Slot 2 shows perch, 6 of them in the record: past those the game could take the salmon kept back.
        keep = {SALMON: Reserve((0, 5, 0, 0))}
        for target in (0, 9):
            for chosen in ({0: [BLUE, "金鱼"]}, {0: [BLUE]}):
                macros = KitchenMacros(self.kitchen())
                slots = self.RECIPES.slots["鱼汤"]
                choices = tuple(self.RECIPES._choice(index, names[0], tuple(slots[index]), keep, tuple(names[1:]))
                                for index, names in chosen.items())
                account = SimpleNamespace(units=lambda *args: (20, True), consume=lambda used, log: [], stock=lambda *args: 6)
                run, portions, refused = _cook_entry(macros, Settings(0, "blue", True, False, None, True),
                                                     PlanEntry("鱼汤", target, choices), self.RECIPES, keep, account,
                                                     lambda run, target: None, None)
                with self.subTest(target=target, chosen=chosen):
                    self.assertEqual((refused, run.stop_reason, run.portions), (None, "reserve_held", 6))
                    self.assertTrue(portions)  # so that the line says how many were made
        self.assertEqual((outcome("reserve_held"), "reserve_held" in DISH_DONE), ("done", True))

    def test_another_ending_ends_the_dish_without_turning(self):
        kitchen = self.kitchen(salmon=20)
        macros = KitchenMacros(kitchen)
        with patch.object(KitchenMacros, "_round", lambda self, run, *args: setattr(run, "stop_reason", "backpack_full")):
            choices = (self.RECIPES._choice(0, SALMON, (BLUE, SALMON, PERCH), {}, (BLUE,)),)
            run, _, refused = _cook_entry(macros, Settings(0, "blue", True, False, None, True),
                                          PlanEntry("鱼汤", 9, choices), self.RECIPES, {}, None,
                                          lambda *args: None, None)
        self.assertEqual((refused, run.stop_reason, run.rounds), (None, "backpack_full", 0))


class SlotsOutTest(unittest.TestCase):
    def test_which_slots_need_another_ingredient(self):
        slots = [(2, SALMON), (0, SALMON), (1, BLUE)]
        self.assertEqual(slots_out(slots, {SALMON: 0, BLUE: 4}), (0, 2))
        self.assertEqual(slots_out(slots, {SALMON: 1, BLUE: 0}), (1, 2))  # slot 0 goes on with the last one
        self.assertEqual(slots_out(slots, {SALMON: 2, BLUE: 1}), ())
        self.assertEqual(slots_out(slots, {BLUE: 0}), (1,))  # only the ingredients asked about


class RotationTest(unittest.TestCase):
    def rotation(self, names, units, quality=None):
        return Rotation([SlotChoice(0, names[0], tuple(names), others=tuple(names[1:]))], max_rank=3,
                        choose=lambda index, name: SlotChoice(index, name, tuple(names)),
                        quality=lambda name: (quality or {}).get(name, 0),
                        units=lambda choice: (units.get(choice.name, 0), choice.name in units))

    @staticmethod
    def turn(rotation, *, cooked):
        rotation.current()
        return rotation.turn([0], cooked)

    def test_lower_quality_first_then_the_larger_stock_then_the_order_chosen(self):
        rotation = self.rotation("甲乙丙丁戊", {"甲": 3, "乙": 9, "丙": 50, "丁": 0}, {"丙": 1})
        self.assertEqual(rotation.names, ("乙", "甲", "丙", "丁", "戊"))

    def test_after_several_misses_what_the_record_lacks_is_not_tried(self):
        names = [f"食材{index}" for index in range(20)]
        rotation = self.rotation(names, {})
        turns = 0
        while self.turn(rotation, cooked=False):
            turns += 1
        self.assertEqual((turns, rotation.gave_up), (MAX_MISSES - 1, True))
        rotation = self.rotation(names, {})
        for _ in range(MAX_MISSES - 1):
            self.turn(rotation, cooked=False)
        self.assertTrue(self.turn(rotation, cooked=True))  # one that was there starts the count again
        self.assertFalse(rotation.gave_up)

    def test_every_one_tried_is_not_giving_up(self):
        rotation = self.rotation([f"食材{index}" for index in range(MAX_MISSES)], {})
        while self.turn(rotation, cooked=False):
            pass
        self.assertFalse(rotation.gave_up)  # review of #1408: nothing was left out

    def test_the_stock_is_enough_only_for_every_slot_at_once(self):
        both, one = ("甲", "乙"), ("甲",)
        self.assertTrue(enough({"甲": 4, "乙": 4}, [(both, 4), (one, 4)]))
        self.assertFalse(enough({"甲": 3, "乙": 9}, [(both, 4), (one, 4)]))
        self.assertFalse(enough({"甲": 4, "乙": 3}, [(both, 4), (one, 4)]))
        self.assertTrue(enough({}, [(both, 0)]))

    def test_a_slot_with_a_choice_leaves_the_other_its_only_one(self):
        choices = [SlotChoice(0, "甲", ("甲", "乙"), others=("乙",)), SlotChoice(1, "甲", ("甲", "乙"))]
        rotation = Rotation(choices, max_rank=3, choose=lambda index, name: SlotChoice(index, name, ("甲", "乙")),
                            quality=lambda name: 0, units=lambda choice: ({"甲": 9, "乙": 3}[choice.name], True))
        for left, cooked, using, most in ((4, 0, "甲甲", 0), (0, 0, "甲甲", 3), (6, 3, "甲甲", 3), (3, 0, "乙甲", 0)):
            turn = rotation.current(left)
            assert turn is not None
            with self.subTest(left=left):
                self.assertEqual(("".join(choice.name for choice in turn.choices), turn.most), (using, most))
            rotation.cooked(cooked)

    def test_slots_that_share_need_their_units_together(self):
        choices = [SlotChoice(index, "甲", ("甲", "乙"), others=("乙",)) for index in (0, 1)]
        rotation = Rotation(choices, max_rank=3, choose=lambda index, name: SlotChoice(index, name, ("甲", "乙")),
                            quality=lambda name: 0, units=lambda choice: ({"甲": 3, "乙": 4}[choice.name], True))
        self.assertEqual(rotation.short(3), "")
        self.assertIn("第 1 格、第 2 格选的食材按库存记录一共只能用 7 个，不够做 4 份（需 8 个）", rotation.short(4))

    def test_long_lists_are_named_in_part(self):
        self.assertEqual(listed("甲乙"), "「甲」「乙」")
        self.assertEqual(listed("甲乙丙丁戊"), "「甲」「乙」「丙」「丁」等 5 种")


class ParseTest(unittest.TestCase):
    def test_a_list_of_ids_is_one_slot_and_unknown_ids_are_said(self):
        recipes = Recipes.load()
        ids = {name: mid for mid, name in recipes.materials.items()}
        fish = [name for name in recipes.slots["时鱼汤"][0]][:3]
        notes: list[str] = []
        materials = [[ids[fish[0]], ids[fish[1]], ids[fish[0]], "999999"], []]
        entries, _ = parse_plan([{"recipe": "时鱼汤", "portions": 7, "materials": materials}], recipes, 0, notes=notes)
        self.assertEqual([(choice.index, choice.names) for choice in entries[0].choices], [(0, (fish[0], fish[1]))])
        self.assertEqual(entries[0].unknown, ())
        self.assertEqual(notes, ["「时鱼汤」第 1 格选的食材有 1 种暂时认不出，只在其余 2 种里选"])
        entries, _ = parse_plan([{"recipe": "时鱼汤", "portions": 7, "materials": [["999999"], None]}], recipes, 0)
        self.assertEqual((entries[0].choices, entries[0].unknown), ((), (0,)))

    def test_a_reserve_of_any_of_them_counts_as_chosen(self):
        logs: list[str] = []
        entry = PlanEntry("鱼汤", 1, (SlotChoice(0, SALMON, (SALMON, BLUE), others=(BLUE,)),))
        log_reserve(logs.append, {BLUE: Reserve((0, 2, 0, 0))}, [entry])
        self.assertFalse(any("没有在清单里指定给槽位" in text for text in logs))

    def test_free_cooking_takes_any_of_them(self):
        data = UnlockData.load()
        name, recipe = next((name, recipe) for name, recipe in data.recipes.items()
                            if recipe.category == "free" and len(recipe.slots[0].names or ()) > 3)
        accepts = tuple(dict.fromkeys(recipe.slots[0].names or ()))
        dish, why = data.dish(name, lambda text: 0, 3, [SlotChoice(0, accepts[1], accepts, others=(accepts[2],))])
        self.assertEqual(why, "")
        assert dish is not None
        self.assertEqual(dish.slots[0].candidates, (accepts[1], accepts[2]))


class RecordUnitsTest(unittest.TestCase):
    KEY = "CN:100001"

    def test_units_within_the_range_and_the_reserve(self):
        from maapetit.agent.cuisine_record import replace_inventory

        recipes = Recipes.load()
        ids = {name: mid for mid, name in recipes.materials.items()}
        with tempfile.TemporaryDirectory() as folder, \
                patch("maapetit.agent.cuisine_record._root", lambda root=None: Path(folder)):
            account = Account(SimpleNamespace(account_key=lambda: self.KEY))  # type: ignore[arg-type]
            self.assertEqual(account.units(SALMON, Reserve(), 3, 3), (0, False))  # nothing scanned yet
            replace_inventory(self.KEY, {ids[SALMON]: [5, 3, 2]}, root=Path(folder))
            self.assertEqual(account.units(SALMON, Reserve(), 3, 3), (10, True))
            self.assertEqual(account.units(SALMON, Reserve(), 3, 1), (5, True))
            self.assertEqual(account.units(SALMON, Reserve((0, 4, 0, 0), (1, 3)), 3, 1), (3, True))
            self.assertEqual(account.units(BLUE, Reserve(), 3, 3), (0, True))  # a whole scan without it
            # A stack the scan could not name may be more of it (review of #1408): 10 are known, not all.
            replace_inventory(self.KEY, {ids[SALMON]: [5, 3, 2]}, unresolved=[{"rank": 0, "stars": 1, "count": 4}],
                              root=Path(folder))
            self.assertEqual(account.units(SALMON, Reserve(), 3, 3), (10, False))
            self.assertEqual(account.units(BLUE, Reserve(), 3, 3), (0, False))
            with patch("maapetit.agent.cuisine_record.read_record", side_effect=TaskStopped("任务已停止")), \
                    self.assertRaises(TaskStopped):
                account.units(SALMON, Reserve(), 3, 3)


if __name__ == "__main__":
    unittest.main()
