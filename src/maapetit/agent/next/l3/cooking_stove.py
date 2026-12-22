"""L3 macros for cooking at the stove: wait for the cooking screen, then cook rounds of the
selected dish until a limit, an empty larder, the quality cap or a full backpack ends it.

A port of the stable ``run_auto_cook_loop`` (``action/cooking.py`` at d1327e0e, and #910 at
9d0be97e) onto the L2 stove vision, with the same timings and checks. As there since #910
(fixes #909, #919), a round counts once the cooking screen is back after the cutscene, without
the reward page, and a full backpack stops the run without counting the round, from its toast.
These changes are deliberate:

* #352: optionally stop when the game says 今日熟练度已满 above 开始烹饪.
* #687: when the cooking screen is gone and nothing on screen is recognised for a while,
  the skip badge was probably missed. Press Esc once (the game's own skip key during the
  cutscene), log it, and carry on as after a recognised skip, instead of timing out.
* The first click of 开始烹饪 and its retry go through one read-only check of the last picture
  (``_check_start``): the button, the slots' quality, the daily limit when it stops the run, the
  chosen ingredients and, when the batch is limited (a portion target or chosen ingredients),
  the batch read off the bar, which must lie within the round's cap. The round counts that
  batch; an unreadable one is never taken for the target. When the picture went stale before
  the click, L1 refuses the click aimed from it, and the round is checked again first. The
  retry is made only when the menu stayed up with nothing recorded since the click; when the
  click's effect cannot be ruled out, the round ends unknown (``cook_start_unknown``) and
  uncounted. A chosen slot whose icon one picture cannot tell (``SlotSeen.verdict`` None) is
  looked at again on the next pictures, at most ``SLOT_MAX_RETRIES`` times; one that surely shows
  another ingredient stops the run, and either way a stop keeps a failure record: the picture
  with each chosen slot's wanted ingredient, what it was taken for and the scores.
* A dish below 掌握 has no batch control: 开始烹饪 alone, and each cook makes 1. When the batch
  is limited and two pictures in a row show no control at all (``CookingStoveVision.batch``),
  the round cooks 1 and counts 1, with no adjustment and no reading. A control that is there
  but does not read still stops the run. Each round looks again: the control appears once the
  dish reaches 掌握. The account record's word on the dish (``bar_expected``) never overrules
  the screen, except that a dish it puts at 掌握 or above with no control stops the run
  (``batch_bar_missing``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from maapetit.agent.cooking_vision import CookStartButton, HighQualityWarningHit, normalize_cook_max_quality
from maapetit.agent.next.l2 import CookingStoveVision, Observation
from maapetit.agent.next.l2.cooking_stove import BarState, Command
from maapetit.agent.task_control import TaskStopped

from .checkpoint import Requirement, Verdict, checkpoint
from .cooking_budget import portions_from_stock, portions_left, round_cap, slots_out
from .cooking_slots import SlotChoice, SlotMacros, SlotPlan, SlotSeen, SlotShown

SLOT_MAX_RETRIES = 2
SLOT_ROW_TOLERANCE = 12  # adjacent ingredient rows are ~93 px apart at 720p
INSUFFICIENT_CONFIRM_FRAMES = 2
DISABLED_CONFIRM_FRAMES = 3
HQ_CONFIRM_MAX_ATTEMPTS = 2
STAGE2_POLL = 0.05
RESULT_REVEAL_TIMEOUT = 1.0
MIRACLE_FEAST_PAUSE = 1.5
ESCAPE_FALLBACK_IDLE = 4.0  # seconds off the cooking screen with nothing recognised
ESCAPE_FALLBACK_MAX = 1  # per round
STOPPED = "任务已停止"
# What a round needs before its slots are checked, asked in this order (``checkpoint``).
PREPARE_REQUIRES = (
    Requirement("no_quality_modal", "没有高品质食材确认弹窗", "hq_warning_modal"),
    Requirement("cooking_screen", "在烹饪界面（看得到「开始烹饪」）", "cooking_ui_closed"),
    Requirement("start_enabled", "「开始烹饪」可用", "ingredients_exhausted"),
    Requirement("daily_room", "今日熟练度未满（开启了熟练度满就停时）", "daily_proficiency_full"),
)
# What the last picture before a click of 开始烹饪 must show, for the first click and a retry
# alike (``_check_start``), asked in this order. The batch is read only when it is limited (a
# portion target or chosen ingredients); then it must read, and be within the round's cap.
START_REQUIRES = (
    Requirement("no_quality_modal", "没有高品质食材确认弹窗", "hq_warning_modal"),
    Requirement("cooking_screen", "在烹饪界面（看得到「开始烹饪」）", "cooking_ui_closed"),
    Requirement("start_enabled", "「开始烹饪」可用", "ingredients_exhausted"),
    Requirement("slot_quality", "右侧槽位都在所选品质范围内", "unknown_slot"),
    Requirement("daily_room", "今日熟练度未满（开启了熟练度满就停时）", "daily_proficiency_full"),
    Requirement("chosen_slots", "指定了食材的槽位里是指定的食材", "ingredient_choice_failed"),
    Requirement("batch_read", "读得出数量条上的份数，或连续两帧都没有数量控件（限定份数时）", "quantity_unknown"),
    Requirement("bar_expected", "料理记录说已到「掌握」的菜，画面上有数量控件（限定份数时）", "batch_bar_missing"),
    Requirement("batch_in_cap", "份数在 1 到本轮上限之间（限定份数时）", "quantity_not_set"),
)
QUANTITY_REREADS = 2  # more pictures to read the batch on before giving up
BARE_FRAMES = 2  # pictures in a row without any batch control before a round cooks 1 on that
STALE_RECHECKS = 2  # times a round is checked again when its picture went stale before the click
QUALITY_RANK = {"white": 0, "blue": 1, "purple": 2, "gold": 3}  # list background colours allowed

QUALITY_DESC = {
    "white": "品质范围：仅白色（普通）（仅普通放行，遇蓝/紫/金槽位或高品质弹窗自动取消并停机）",
    "blue": "品质范围：蓝色及以下（普通/蓝色放行，高品质弹窗自动取消并停机）",
    "purple": "品质范围：紫色及以下（普通/蓝/紫色放行并自动确认高品质弹窗，遇金色槽位停机）",
    "gold": "品质范围：金色及以下（全部品质放行并自动确认高品质弹窗）",
}
_QUALITY_SHORT = {"white": "仅白色（普通）", "blue": "蓝色及以下", "purple": "紫色及以下", "gold": "金色及以下"}
_QUALITY_DETAIL = {"white": "仅普通（白色）", "blue": "普通/蓝色", "purple": "普通/蓝/紫色", "gold": "普通/蓝/紫/金色"}
# Stop reasons that come from the ingredients in the slots, not from the dish or the run.
QUALITY_STOPS = ("blue_slot", "purple_slot", "gold_slot", "no_slots", "unknown_slot",
                 "hq_warning_modal", "hq_confirm_no_response")


def slot_block_message(reason: str, tier: str) -> str:
    short, detail = _QUALITY_SHORT[tier], _QUALITY_DETAIL[tier]
    return {
        "blue_slot": f"检测到蓝色（优质）食材已进入右侧槽位，超出所选品质范围（{short}），已自动停机。",
        "purple_slot": f"检测到紫色（特优）食材已进入右侧槽位，超出所选品质范围（{short}），已自动停机。",
        "gold_slot": f"检测到金色（顶级）食材已进入右侧槽位，超出所选品质范围（{short}），已自动停机。",
        "no_slots": "未检测到右侧食材槽位，已自动停机。",
        "unknown_slot": f"右侧食材槽位底色未能确认为允许的品质（{detail}，可能材料不足或槽位遮挡），已自动停机。",
    }.get(reason, f"右侧食材槽位未通过品质校验（{short}），已自动停机。")


@dataclass(frozen=True)
class StoveTimings:
    """The stable loop's timings; tests shorten the waits."""

    settle: float = 0.35  # after the menu comes back
    double_check: float = 0.14  # between the two clear frames before a click
    poll: float = 0.10
    start_wait: float = 3.0  # for the cooking screen when the run starts
    post_click: float = 4.5  # for the cutscene to start after 开始烹饪
    retry_after: float = 1.8  # one more click when the screen did not react
    disabled_confirm: float = 0.80
    hq_confirm_retry: float = 0.50
    round_clear: float = 22.0  # for the round to come back to the menu
    quantity_delay: float = 0.12
    backpack_poll: float = 0.25
    backpack_watch: float = 2.0
    escape_idle: float = ESCAPE_FALLBACK_IDLE


@dataclass
class CookRun:
    rounds: int = 0
    stop_reason: str = ""
    hq_cancels: int = 0
    hq_confirms: int = 0
    esc_presses: int = 0
    quantity_clicks: int = 0
    escape_fallbacks: int = 0
    portions: int = 0  # dishes made, read off the batch bar (only when the batch is limited)
    notes: list[str] = field(default_factory=list)
    used: list[Used] = field(default_factory=list)  # what the rounds took from the stock (``track_use``)
    # The chosen slots (index) whose ingredient cannot fill another portion, when that ended a cook
    # with ``rotate``: the plan may put another ingredient there.
    spent: tuple[int, ...] = ()


@dataclass(frozen=True)
class Used:
    """What one slot gave in one round: ``units`` of ``name`` (one a dish), its background
    ``rank`` and its star level when the slot was filled from one known stack (None otherwise)."""

    name: str
    rank: int | None
    stars: int | None
    units: int


@dataclass
class _Showcase:
    """Keeps one picture of a 奇迹盛宴 result page per round (stable ``_MiracleFeastScreenshot``)."""

    directory: Path | None
    mask_uid: bool = True
    handled: bool = False
    reveal_deadline: float | None = None


# The settled cooking screen: the picture with its button, or with the high-quality modal.
_Menu = tuple[Observation, CookStartButton | HighQualityWarningHit] | None


@dataclass
class _StartRules:
    """What ``_check_start`` holds a picture to during one round."""

    tier: str
    daily_full_stops: bool = False
    cap: int | None = None  # most portions the round may cook; None: the batch is not limited
    plans: tuple["SlotPlan", ...] = ()
    rows: list[int] = field(default_factory=list)  # slot rows seen this round: one gone is unknown
    bar_expected: bool | None = None  # the record: True at 掌握 or above, False below it, None unknown
    bare: int = 0  # pictures in a row, up to the last one looked at, that showed no batch control


@dataclass(frozen=True)
class _StartCheck:
    """``_check_start``'s answer for one picture: the verdict and what was read on the way."""

    observation: Observation
    verdict: Verdict
    button: CookStartButton | None = None
    warning: HighQualityWarningHit | None = None
    slot_reason: str = ""  # the slot check's own reason (blue_slot, unknown_slot, …)
    slots: tuple[tuple[tuple[int, int], str], ...] = ()
    batch: int | None = None
    bar: BarState | None = None  # what the batch controls showed (``Batch.state``), when looked at
    choices: tuple[SlotSeen, ...] = ()  # what the chosen slots showed, when looked at

    @property
    def reason(self) -> str:
        failed = self.verdict.failed
        if failed is None:
            return ""
        return self.slot_reason if failed.fact == "slot_quality" and self.slot_reason else failed.reason


@dataclass(frozen=True)
class _Ready:
    """A picture 开始烹饪 may be clicked on, its button, and the batch it cooks (read off the bar
    on that picture, 1 when it has no batch control; None when the batch is not limited)."""

    observation: Observation
    button: CookStartButton
    batch: int | None
    rules: _StartRules
    bare: bool = False  # no batch control: the game cooks 1


class StoveMacros:
    """L3 for the cooking screen: the run, its rounds, the check before each click of 开始烹饪
    and the count. Holds only the stove's L2 vision and, to choose ingredients, the slot macros
    (``SlotMacros``), which never click 开始烹饪."""

    def __init__(self, stove: CookingStoveVision, timings: StoveTimings = StoveTimings(), *,
                 slots: SlotMacros | Callable[[], SlotMacros | None] | None = None):
        self._stove = stove
        self._slots = slots
        self.t = timings

    @property
    def slots(self) -> SlotMacros | None:
        """The slot macros for chosen ingredients. Given as a function, they are built the first
        time a round has chosen ingredients or a round's use is noted (``track_use``), so
        cooking the selected dish without noting what it uses never builds them."""
        if self._slots is not None and not isinstance(self._slots, SlotMacros):
            self._slots = self._slots()
        return self._slots

    # ── passthroughs for the layer above ────────────────────────────────
    @property
    def ready(self) -> bool:
        return self._stove.ready

    @property
    def stopped(self) -> bool:
        return self._stove.stopped

    def log(self, text: str) -> None:
        self._stove.log(text)

    def overlay(self):
        """Floating progress next to the game window."""
        return self._stove.overlay()

    def account_key(self) -> str | None:
        return self._stove.account_key(self._stove.observe())

    def shown_slots(self, names: Sequence[Sequence[str]] | None = None) -> list[SlotShown]:
        """Each slot's ingredient on the cooking screen now (``SlotMacros.shown``); empty without
        the ingredient pictures."""
        slots = self.slots
        return [] if slots is None else slots.shown(self._stove.observe(), names)

    def _check_stop(self) -> None:
        """A stop ends every macro with ``TaskStopped``: it produces no result and says nothing
        about what the game did (the layer above may log what was done before re-raising)."""
        if self._stove.stopped:
            raise TaskStopped(STOPPED)

    # ── questions ───────────────────────────────────────────────────────
    def dish_status(self) -> str | None:
        """The selected dish's action area: cookable, daily_full, unlearned, no_ingredients
        or unknown. None when the cooking screen is not up."""
        observation = self._stove.observe()
        button = self._stove.button(observation)
        if button is None:
            return "unlearned" if self._stove.unlearned(observation) else None
        return self._stove.dish_status(observation, button)

    # ── macros ──────────────────────────────────────────────────────────
    def _showcase(self, run: CookRun, showcase: _Showcase, observation: Observation) -> bool:
        """True while waiting for the result banner or saving a 奇迹盛宴 picture."""
        stove = self._stove
        self._check_stop()
        if showcase.directory is None or showcase.handled:
            return False
        title = stove.result_title(observation)
        if title is None:
            now = stove.now()
            if showcase.reveal_deadline is None:
                showcase.reveal_deadline = now + RESULT_REVEAL_TIMEOUT
            if now < showcase.reveal_deadline:
                stove.wait(STAGE2_POLL)
                return True
        showcase.handled = True
        self._check_stop()
        if title != "miracle_feast":
            return False
        stove.wait(MIRACLE_FEAST_PAUSE)
        self._check_stop()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = showcase.directory / f"{stamp}-{uuid4().hex[:8]}.png"
        try:
            stove.save_screenshot(observation, path, mask_uid=showcase.mask_uid)
        except Exception as error:  # noqa: BLE001 - a lost picture must not end the run
            if isinstance(error, TaskStopped):
                raise
            stove.log(f"奇迹盛宴截图保存失败，继续烹饪（{type(error).__name__}）。")
        else:
            stove.log(f"已保存奇迹盛宴截图：{path.name}")
        return True

    def _wait_for_menu(self, run: CookRun, tier: str, screenshots: Path | None, mask_uid: bool) -> bool:
        """Reach the cooking screen, clearing a cutscene or reward left over from a manual cook."""
        stove, t = self._stove, self.t
        start_deadline = stove.now() + max(0.2, t.start_wait)
        hard_deadline = start_deadline + 12.0
        skipper = stove.skipper(screenshots=screenshots is not None)
        showcase = _Showcase(screenshots, mask_uid)
        next_esc = 0.0
        while True:
            self._check_stop()
            observation = stove.observe()
            warning = stove.warning(observation)
            if warning is not None:
                run.hq_cancels += 1
                stove.log("当前已弹出高品质食材确认提醒，正在点击「取消」并安全停机。")
                stove.dismiss_warning(observation, warning)
                run.stop_reason = "hq_warning_modal"
                return False
            if stove.button(observation) is not None:
                return True
            now = stove.now()
            decision = stove.skip_step(skipper, observation, now)
            rest = t.poll
            deadline_now = now
            if decision.action == "esc":
                if now >= next_esc:
                    if decision.kind == "stage2" and self._showcase(run, showcase, observation):
                        start_deadline = max(start_deadline, stove.now() + 4.0)
                        hard_deadline = max(hard_deadline, start_deadline + 12.0)
                        continue
                    if stove.skip(observation, decision).stale:
                        continue  # nothing went out: decide again on a new picture
                    run.esc_presses += 1
                    done = stove.now()
                    skipper.on_acted(decision, done)
                    next_esc = done + decision.cooldown
                    if decision.kind != "stage2":
                        start_deadline = min(hard_deadline, max(start_deadline, done + 4.0))
                    deadline_now = done
                rest = min(t.poll, STAGE2_POLL) if skipper.phase == "stage2" else t.poll
            elif decision.kind in ("reward_fade", "reward_closing"):
                rest = min(t.poll, STAGE2_POLL) if decision.kind == "reward_fade" else t.poll
            if deadline_now >= start_deadline:
                stove.log("未检测到烹饪界面与「开始烹饪」按钮，请先在灶台打开烹饪界面并选好菜谱后再启动。")
                run.stop_reason = "cooking_ui_not_found"
                return False
            stove.wait(rest)

    def _settled_menu(self) -> _Menu:
        """A redraw can hide the button once, then leave it dim for one more frame."""
        stove, delay = self._stove, self.t.double_check

        def read() -> _Menu:
            observation = stove.observe()
            warning = stove.warning(observation)
            if warning is not None:
                return observation, warning
            button = stove.button(observation)
            return (observation, button) if button is not None else None

        menu = read()
        if menu is None:
            stove.wait(delay)
            self._check_stop()
            menu = read()
        if menu is not None and not isinstance(menu[1], HighQualityWarningHit) and menu[1].dimmed:
            stove.wait(delay)
            self._check_stop()
            return read()
        return menu

    def _slot_quality(self, observation: Observation, tier: str, rows: list[int]) -> tuple[list[tuple[tuple[int, int], str]], str]:
        """The slots on ``observation`` and why they do not pass (empty when they do). ``rows``
        collects the slot rows seen so far in the round: a picture missing one is unknown."""
        report = self._stove.slots(observation, tier)
        seen = [slot.center[1] for slot in report.slots]
        for y in seen:
            if not any(abs(y - prev) <= SLOT_ROW_TOLERANCE for prev in rows):
                rows.append(y)
        reason = report.blocked_reason
        if report.allowed and len(seen) != len(rows):
            reason = "unknown_slot"
        return [(slot.center, slot.rarity) for slot in report.slots], reason

    def _check_start(self, observation: Observation, rules: _StartRules) -> _StartCheck:
        """May 开始烹饪 be clicked on ``observation``? Read-only: it looks, never acts. Everything
        is read off this one picture (``START_REQUIRES``): the button, the slots' quality, the
        daily limit when it stops the run, the chosen ingredients and, when the batch is limited,
        the batch, which must read and lie within ``rules.cap``. An unreadable batch or an
        unconfirmed slot is unsure: the caller may look again.

        A picture with no batch control at all counts 1 once the picture before it, looked at for
        the controls too, showed none either (``BARE_FRAMES``); on the first such picture the
        batch is unsure. ``rules.bare`` keeps that count, and a picture whose controls are not
        looked at sets it back to 0."""
        stove = self._stove
        slots: list[tuple[tuple[int, int], str]] = []
        slot_reason: list[str] = [""]
        choices: list[SlotSeen] = []
        batch: list[int | None] = [None]
        bar: list[BarState | None] = [None]
        bare_before, rules.bare = rules.bare, 0
        warning = stove.warning(observation)
        button = stove.button(observation) if warning is None else None

        def quality() -> bool | None:
            found, reason = self._slot_quality(observation, rules.tier, rules.rows)
            slots[:], slot_reason[0] = found, reason
            if not reason:
                return True
            return None if reason in ("unknown_slot", "no_slots") else False

        def batch_read() -> bool | None:
            if rules.cap is None:
                return True
            assert button is not None
            seen = stove.batch(observation, button)
            bar[0] = seen.state
            if seen.state == "none":
                rules.bare = bare_before + 1
                if rules.bare < BARE_FRAMES:
                    return None  # one picture without controls: look at the next one too
            batch[0] = seen.count
            return True if batch[0] is not None else None

        def batch_in_cap() -> bool:
            count = batch[0]
            return rules.cap is None or (count is not None and 1 <= count <= rules.cap)

        def chosen() -> bool | None:
            if not rules.plans:
                return True
            macros = self.slots
            if macros is None:
                return False
            choices[:] = [macros.seen(plan, observation) for plan in rules.plans]
            verdicts = [seen.verdict for seen in choices]
            if any(verdict is False for verdict in verdicts):
                return False
            return True if all(verdicts) else None  # an icon this picture cannot tell: look again

        verdict = checkpoint(START_REQUIRES, {
            "no_quality_modal": lambda: warning is None,
            "cooking_screen": lambda: button is not None,
            "start_enabled": lambda: button is not None and button.enabled,
            "slot_quality": quality,
            "daily_room": lambda: (not rules.daily_full_stops or button is None
                                   or stove.dish_status(observation, button) != "daily_full"),
            "chosen_slots": chosen,
            "batch_read": batch_read,
            "bar_expected": lambda: bar[0] != "none" or rules.bar_expected is not True,
            "batch_in_cap": batch_in_cap,
        })
        return _StartCheck(observation, verdict, button, warning, slot_reason[0], tuple(slots), batch[0], bar[0],
                           tuple(choices))

    def _refuse(self, run: CookRun, check: _StartCheck, rules: _StartRules, when: str, *, retries: int = 0,
                rechecks: int = 0) -> None:
        """End the round on a failed ``_check_start``: set the reason, say why, and close the
        high-quality modal when that was it."""
        stove = self._stove
        failed = check.verdict.failed
        assert failed is not None
        run.stop_reason = check.reason
        fact = failed.fact
        if fact == "no_quality_modal" and check.warning is not None:
            run.hq_cancels += 1
            stove.log(f"{when}检测到高品质食材确认弹窗，正在点击「取消」并安全停机。")
            stove.dismiss_warning(check.observation, check.warning)
        elif fact in ("cooking_screen", "start_enabled"):
            stove.log(f"{when}检测到烹饪按钮不可用或界面关闭（已完成 {run.rounds} 轮），自动做菜安全停止。")
        elif fact == "slot_quality":
            # Every slot stop keeps its picture: a slot above the range is as worth seeing as one
            # that could not be read (realtest 2026-12-19: a blue stop with nothing to look at).
            stove.diagnostic(check.reason, check.observation, {
                "phase": when, "rounds": run.rounds, "max_quality": rules.tier, "retries": retries,
                "slots": list(check.slots),
            })
            stove.log(f"{slot_block_message(check.reason, rules.tier)}（已完成 {run.rounds} 轮，已保存失败现场）")
        elif fact == "daily_room":
            stove.log(f"这道菜今日熟练度已满（共完成 {run.rounds} 轮），不再继续做。")
        elif fact == "chosen_slots":
            off = [seen for seen in check.choices if seen.verdict is not True]
            what = "；".join(seen.describe() for seen in off)
            stove.diagnostic(f"{when}槽位里的食材和指定的不一致", check.observation, {
                "phase": when, "rounds": run.rounds, "rechecks": rechecks,
                "slots": [seen.record() for seen in check.choices],
            })
            run.notes.append(f"{when}槽位里的食材和指定的不一致" + (f"（{what}）" if what else ""))
            stove.log(f"{when}发现槽位里的食材和指定的不一致" + (f"（{what}）" if what else "")
                      + f"，这道菜不再继续做（已完成 {run.rounds} 轮），已保存失败现场。")
        elif fact == "batch_read":
            stove.log(f"{when}读不出数量条上的份数（已复读 {QUANTITY_REREADS} 次，已完成 {run.rounds} 轮），"
                      "为免多做已停止，没有点击「开始烹饪」。")
        elif fact == "bar_expected":
            stove.log(f"{when}连续两帧都没有看到数量条，但料理记录里这道菜的熟练度已到「掌握」，应该可以调份数"
                      f"（已完成 {run.rounds} 轮）。为免做错份数已停止，没有点击「开始烹饪」；"
                      "请核对游戏账号和料理记录（可以重新运行「扫描料理菜谱（重构版）」）。")
        else:
            stove.log(f"{when}数量条显示 {check.batch} 份，不在本轮可做的 1～{rules.cap} 份之内"
                      f"（已完成 {run.rounds} 轮），为免多做已停止。")

    def _prepare(self, run: CookRun, tier: str, auto_max: bool, daily_full_stops: bool,
                 want: int | None = None, plans: Sequence[SlotPlan] = (),
                 bar_expected: bool | None = None) -> _Ready | None:
        """Check the ingredient slots on two clear frames after the last quantity change, setting
        the batch first: to ``want`` when given (the round's cap), else to the most allowed when
        ``auto_max``. The second clear frame is the last picture before the click and goes
        through ``_check_start``. Returns it, ready to click, or None with ``run.stop_reason`` set.

        With ``want``, every clear frame is also looked at for the batch controls, so that two
        pictures in a row without any (``set_quantity`` clicks nothing then) make a batch of 1."""
        stove, t = self._stove, self.t
        menu = self._settled_menu()
        self._check_stop()
        modal: tuple[Observation, HighQualityWarningHit] | None = None
        screen: tuple[Observation, CookStartButton] | None = None
        if menu is not None:
            seen, found = menu
            if isinstance(found, HighQualityWarningHit):
                modal = seen, found
            else:
                screen = seen, found
        verdict = checkpoint(PREPARE_REQUIRES, {
            "no_quality_modal": lambda: modal is None,
            "cooking_screen": lambda: screen is not None,
            "start_enabled": lambda: screen is not None and screen[1].enabled,
            "daily_room": lambda: (not daily_full_stops or screen is None
                                   or stove.dish_status(*screen) != "daily_full"),
        })
        if not verdict.go and verdict.failed is not None:
            run.stop_reason = verdict.failed.reason
            if modal is not None:
                run.hq_cancels += 1
                stove.log("检测到高品质食材确认弹窗，正在点击「取消」并安全停机。")
                stove.dismiss_warning(modal[0], modal[1])
            elif verdict.failed.fact == "cooking_screen":
                stove.log(f"烹饪界面已关闭或离开（已完成 {run.rounds} 轮），自动做菜安全停止。")
            elif verdict.failed.fact == "start_enabled":
                stove.log(f"「开始烹饪」按钮当前不可用（材料已耗尽或未满足配方，共完成 {run.rounds} 轮），自动做菜安全停止。")
            else:
                stove.log(f"这道菜今日熟练度已满（共完成 {run.rounds} 轮），不再继续做。")
            return None
        assert screen is not None
        observation, button = screen

        rules = _StartRules(tier, daily_full_stops, want, tuple(plans), bar_expected=bar_expected)
        looked: Observation | None = None  # the last picture ``set_quantity`` looked at
        retries = rereads = rechecks = clear_frames = 0
        adjust = auto_max or want is not None
        readjusted = False  # adjusted again after a picture without the bar
        unset = False  # the adjustment saw no bar, so it set nothing
        phase = "初检"
        current: CookStartButton | None = button
        while True:
            self._check_stop()
            if clear_frames == 1:
                # The second clear frame: the last picture before the click, checked whole.
                check = self._check_start(observation, rules)
                if check.verdict.go and check.button is not None:
                    return _Ready(observation, check.button, check.batch, rules, bare=check.bar == "none")
                failed = check.verdict.failed
                fact = failed.fact if failed is not None else ""
                if check.verdict.unsure and fact == "slot_quality" and retries < SLOT_MAX_RETRIES:
                    clear_frames = 0
                    retries += 1
                    stove.log(f"食材槽位{phase}未确认（{check.reason}），复核 {retries}/{SLOT_MAX_RETRIES}。")
                elif check.verdict.unsure and fact == "chosen_slots" and rechecks < SLOT_MAX_RETRIES:
                    # The slots were clear on this picture too: the next one is checked whole again.
                    rechecks += 1
                    what = "；".join(seen.describe() for seen in check.choices if seen.verdict is not True)
                    stove.log(f"指定食材的槽位没认准（{what}），再看一帧确认（{rechecks}/{SLOT_MAX_RETRIES}）。")
                elif check.verdict.unsure and fact == "batch_read" and rereads < QUANTITY_REREADS:
                    # The slots were clear on this picture too: the next one is checked whole again.
                    rereads += 1
                    if check.bar == "none":
                        stove.log(f"画面上没有数量条，再看一帧确认（{rereads}/{QUANTITY_REREADS}）。")
                    else:
                        stove.log(f"数量条上的份数没读出来，复读 {rereads}/{QUANTITY_REREADS}。")
                elif (fact in ("batch_in_cap", "batch_read", "bar_expected") and unset and not readjusted
                      and check.bar not in (None, "none")):
                    # The adjustment saw no bar on its picture, this one shows it: adjust after all
                    # (once), rather than stop on a batch never set (review of #955).
                    readjusted, adjust, rules.bare, clear_frames = True, True, 0, 0
                    stove.log("调量时那一帧没看到数量条，这一帧看到了，重新调量。")
                    continue
                else:
                    self._refuse(run, check, rules, "开火前", retries=retries, rechecks=rechecks)
                    return None
            else:
                slots, reason = self._slot_quality(observation, tier, rules.rows)
                if reason:
                    rules.bare = 0  # this picture's batch controls were not looked at
                    if reason not in ("unknown_slot", "no_slots") or retries >= SLOT_MAX_RETRIES:
                        run.stop_reason = reason
                        stove.diagnostic(reason, observation, {
                            "phase": phase, "rounds": run.rounds, "max_quality": tier, "retries": retries,
                            "expected_rows": rules.rows, "slots": slots,
                        })
                        stove.log(f"{slot_block_message(reason, tier)}（已完成 {run.rounds} 轮，已保存失败现场）")
                        return None
                    clear_frames = 0
                    retries += 1
                    stove.log(f"食材槽位{phase}未确认（{reason}），复核 {retries}/{SLOT_MAX_RETRIES}。")
                else:
                    if adjust and current is not None:
                        adjust = False
                        if want is not None:
                            quantity = stove.set_quantity(observation, current, want)
                        else:
                            quantity = stove.maximize(observation, current, delay=t.quantity_delay)
                        run.quantity_clicks += quantity.actions
                        observation, current = quantity.observation, quantity.button
                        looked = observation
                        rules.bare = 1 if quantity.state == "none" else 0
                        unset = quantity.state == "none"
                        self._check_stop()
                        if quantity.warning is not None:
                            run.hq_cancels += 1
                            stove.log("调整数量时检测到高品质食材确认弹窗，正在点击「取消」并安全停机。")
                            stove.dismiss_warning(quantity.observation, quantity.warning)
                            run.stop_reason = "hq_warning_modal"
                            return None
                        if current is None or not current.enabled:
                            run.stop_reason = "ingredients_exhausted" if current is not None else "cooking_ui_closed"
                            stove.log(f"调整数量后烹饪按钮不可用或界面关闭（已完成 {run.rounds} 轮），自动做菜安全停止。")
                            return None
                        if want is not None and quantity.count is not None and quantity.count > want:
                            # − did not land: cooking now would use more than asked for.
                            run.stop_reason = "quantity_not_set"
                            stove.log(f"数量条仍显示 {quantity.count} 份，没能调到 {want} 份（已完成 {run.rounds} 轮），"
                                      "为免多做已停止。")
                            return None
                        if quantity.actions:
                            phase = "调量后"
                            continue
                    elif want is not None and current is not None and observation is not looked:
                        bare = stove.batch(observation, current).state == "none"
                        if not bare and unset and not readjusted:
                            # The adjustment saw no bar on one picture, this one shows it: adjust
                            # after all (once), rather than stop on a batch never set (review of #955).
                            readjusted, adjust, rules.bare, clear_frames = True, True, 0, 0
                            continue
                        rules.bare = rules.bare + 1 if bare else 0
                    clear_frames += 1
                    phase = "开火前确认"
            if t.double_check > 0:
                stove.wait(t.double_check)
            self._check_stop()
            observation = stove.observe()
            warning = stove.warning(observation)
            if warning is not None:
                run.hq_cancels += 1
                stove.log("检测到高品质食材确认弹窗，正在点击「取消」并安全停机。")
                stove.dismiss_warning(observation, warning)
                run.stop_reason = "hq_warning_modal"
                return None
            current = stove.button(observation)
            if current is None or not current.enabled:
                run.stop_reason = "ingredients_exhausted" if current is not None else "cooking_ui_closed"
                stove.log(f"确认帧检测到烹饪按钮不可用或界面关闭（已完成 {run.rounds} 轮），自动做菜安全停止。")
                return None

    def _unconfirmed(self, run: CookRun, why: str) -> bool:
        """End the round when what a click of 开始烹饪 did cannot be known: nothing is counted and
        nothing is clicked again, and the player is asked to check what was used."""
        run.stop_reason = "cook_start_unknown"
        self._stove.log(f"点击「开始烹饪」后{why}，无法确认这一下有没有开始烹饪（已完成 {run.rounds} 轮，"
                        "这一轮没有计入）。为免重复做菜已停止，请到背包核对实际消耗的食材。")
        return False

    def _round(self, run: CookRun, ready: _Ready, command: Command, screenshots: Path | None,
               mask_uid: bool) -> bool:
        """See the round through after ``command``, the click of 开始烹饪 on ``ready``. True when
        the cooking screen is back and the round counted; False with ``run.stop_reason`` set.

        One retry when the menu stays: only when every picture since the click showed the menu
        and nothing (focus, any input) was recorded since the first of them, which shows the
        click did nothing, and when ``_check_start`` passes again on the latest picture with the
        same batch. The retry never changes ingredients or the batch. Otherwise the round ends,
        as unknown when the click's effect cannot be ruled out."""
        stove, t = self._stove, self.t
        rules = ready.rules
        tier = rules.tier
        allow_hq = tier in ("purple", "gold")
        click_started = stove.now()
        watch: Observation | None = None  # the first picture after our last input
        budget = max(t.post_click, t.round_clear)
        round_deadline = click_started + budget
        hard_deadline = round_deadline + 12.0
        click_retries = hq_attempts = disabled_streak = escapes = 0
        next_hq_confirm = 0.0
        disabled_since: float | None = None
        left_menu = False
        sequence_seen = False  # the skipper recognised a stage of this round (skip badge, showcase, reward)
        next_backpack_check = click_started
        idle_since: float | None = None
        skipper = stove.skipper(screenshots=screenshots is not None)
        showcase = _Showcase(screenshots, mask_uid)
        next_esc = 0.0

        while True:
            self._check_stop()
            now = stove.now()
            observation = stove.observe()
            if watch is None:
                watch = observation

            # The high-quality modal comes before anything else.
            warning = stove.warning(observation, structural=True)
            if warning is not None:
                disabled_streak, disabled_since = 0, None
                if not allow_hq:
                    run.hq_cancels += 1
                    stove.log(f"触发高品质食材确认弹窗拦截（共完成 {run.rounds} 轮），正在点击「取消」并停机。")
                    stove.dismiss_warning(observation, warning)
                    run.stop_reason = "hq_warning_modal"
                    return False
                if now < next_hq_confirm:
                    stove.wait(t.poll)
                    continue
                if hq_attempts < HQ_CONFIRM_MAX_ATTEMPTS:
                    confirmed = stove.start(observation, warning)
                    if confirmed.stale:
                        continue  # nothing went out: decide again on a new picture
                    command, watch = confirmed, None
                    hq_attempts += 1
                    run.hq_confirms += 1
                    if run.hq_confirms == 1:
                        stove.log("检测到高品质食材确认弹窗，当前品质范围允许使用，已自动点击「开始烹饪」确认。")
                    done = stove.now()
                    click_started = next_backpack_check = done
                    round_deadline = max(round_deadline, done + budget)
                    hard_deadline = max(hard_deadline, round_deadline + 12.0)
                    next_hq_confirm = done + max(0.0, t.hq_confirm_retry)
                    continue
                run.hq_cancels += 1
                stove.log(f"点击高品质弹窗「开始烹饪」后未进入烹饪（共完成 {run.rounds} 轮），正在点击「取消」并停机。")
                stove.dismiss_warning(observation, warning)
                run.stop_reason = "hq_confirm_no_response"
                return False

            current = stove.button(observation)
            # A full backpack still plays the cutscene but grants nothing. Read the short toast
            # before sending Skip, and once more when the menu is back.
            returned = current is not None and left_menu
            if returned or (now >= next_backpack_check and now - click_started <= t.backpack_watch):
                full = stove.backpack_full(observation)
                self._check_stop()
                next_backpack_check = now + t.backpack_poll
                if full:
                    run.stop_reason = "backpack_full"
                    stove.log(f"背包已满，请先清理背包。自动做菜已停止（已完成 {run.rounds} 轮，本轮未计入）。")
                    return False

            if returned:
                run.rounds += 1
                if run.rounds == 1 or run.rounds % 5 == 0:
                    stove.log(f"已完成第 {run.rounds} 轮烹饪。")
                if t.settle > 0:
                    stove.wait(t.settle)
                return True

            rest = t.poll
            deadline_now = now
            if current is None:
                # Cutscene Esc → rapid clicks through the showcase → dismiss 获得物品.
                disabled_streak, disabled_since = 0, None
                left_menu = True
                decision = stove.skip_step(skipper, observation, now)
                idle = decision.action != "esc" and decision.kind in ("idle", "none", "done")
                idle_since = (idle_since if idle_since is not None else now) if idle else None
                sequence_seen = sequence_seen or not idle
                if decision.action == "esc":
                    if now >= next_esc:
                        if decision.kind == "stage2" and self._showcase(run, showcase, observation):
                            round_deadline = max(round_deadline, stove.now() + 10.0)
                            hard_deadline = max(hard_deadline, round_deadline + 12.0)
                            continue
                        if stove.skip(observation, decision).stale:
                            continue  # nothing went out: decide again on a new picture
                        run.esc_presses += 1
                        done = stove.now()
                        skipper.on_acted(decision, done)
                        next_esc = done + decision.cooldown
                        if decision.kind != "stage2":
                            round_deadline = min(hard_deadline, max(round_deadline, done + 10.0))
                        deadline_now = done
                    rest = min(t.poll, STAGE2_POLL) if skipper.phase == "stage2" else t.poll
                elif decision.kind in ("reward_fade", "reward_closing"):
                    rest = min(t.poll, STAGE2_POLL) if decision.kind == "reward_fade" else t.poll
                elif (idle_since is not None and not sequence_seen and escapes < ESCAPE_FALLBACK_MAX
                      and now - idle_since >= t.escape_idle):
                    # Nothing recognised for a while: the skip badge may not match this display.
                    # Never after the skipper has seen this round's cutscene, showcase or reward:
                    # then the round is past the cutscene, and an Esc would only restart the taps.
                    escapes += 1
                    run.escape_fallbacks += 1
                    stove.log("烹饪过场中未识别到跳过按钮，已按一次 Esc 跳过，之后按正常流程处理结算。")
                    done = stove.now()
                    decision = stove.blind_skip(skipper, done)
                    run.esc_presses += 1
                    next_esc = done + decision.cooldown
                    round_deadline = min(hard_deadline, max(round_deadline, done + 10.0))
                    idle_since = None
            elif not current.enabled:
                if current.dimmed:
                    # A modal scrim or the cutscene fade darkens the active button: never take it
                    # for an empty larder; the modal check or the cutscene resolves it.
                    disabled_streak, disabled_since = 0, None
                else:
                    disabled_streak += 1
                    if disabled_since is None:
                        disabled_since = now
                    insufficient = current.kind == "insufficient"
                    frames = INSUFFICIENT_CONFIRM_FRAMES if insufficient else DISABLED_CONFIRM_FRAMES
                    seconds = 0.0 if insufficient else max(0.0, t.disabled_confirm)
                    if disabled_streak >= frames and now - disabled_since >= seconds:
                        run.stop_reason = "ingredients_exhausted"
                        stove.log(f"「开始烹饪」按钮变为不可用（已完成 {run.rounds} 轮），自动做菜安全停止。")
                        return False
            else:
                disabled_streak, disabled_since = 0, None
                if now - click_started >= t.retry_after:
                    if not self._unchanged(command, watch):
                        return self._unconfirmed(run, "切换过窗口或有别的输入")
                    if click_retries < 1:
                        check = self._check_start(observation, rules)
                        if not check.verdict.go or check.button is None:
                            self._refuse(run, check, rules, "重试前")
                            return False
                        if check.batch != ready.batch:
                            run.stop_reason = "quantity_not_set"
                            stove.log(f"重试前数量条从 {ready.batch} 份变成了 {check.batch} 份，不再点击"
                                      f"（已完成 {run.rounds} 轮），自动做菜安全停止。")
                            return False
                        retry = stove.start(observation, check.button)
                        if retry.stale:
                            run.stop_reason = "start_stale"
                            stove.log(f"重试前画面刚刚过期（切换了窗口或有别的输入），没有再点击（已完成 {run.rounds} 轮），"
                                      "自动做菜安全停止。")
                            return False
                        command, watch = retry, None
                        click_retries += 1
                        click_started = next_backpack_check = now
                        continue
                    run.stop_reason = "cook_start_no_response"
                    stove.log(f"点击「开始烹饪」后未进入烹饪（可能背包已满或配方不可制作，已完成 {run.rounds} 轮），自动做菜安全停止。")
                    return False

            if deadline_now >= round_deadline:
                run.stop_reason = "round_timeout"
                stove.log(f"等待本轮烹饪结算超时（已完成 {run.rounds} 轮，这一轮没有计入），自动做菜安全停止。"
                          "这一轮可能已经用掉了食材，请到背包核对。")
                return False
            if not left_menu and now - click_started >= t.post_click:
                if not self._unchanged(command, watch):
                    return self._unconfirmed(run, "切换过窗口或有别的输入")
                run.stop_reason = "cook_start_no_response"
                stove.log(f"等待进入烹饪超时（已完成 {run.rounds} 轮），自动做菜安全停止。")
                return False
            stove.wait(rest)

    def _unchanged(self, command: Command, watch: Observation | None) -> bool:
        """Every picture since our last input was taken without a focus change or any other
        input in between: then a menu still up shows the input did nothing."""
        return (not command.uncertain and not command.focus_lost and watch is not None
                and self._stove.current(watch))

    def cook(self, *, max_rounds: int = 0, max_portions: int = 0, max_quality: str = "blue", max_stars: int = 3,
             auto_max: bool = True,
             stop_when_daily_full: bool = False, screenshots: Path | None = None, mask_uid: bool = True,
             progress: Callable[[CookRun], None] | None = None, wait_for_menu: bool = True,
             choices: Sequence[SlotChoice] = (), bar_expected: bool | None = None,
             slot_names: Sequence[Sequence[str]] | None = None, track_use: bool = False,
             rotate: bool = False) -> CookRun:
        """Cook the selected dish. ``max_portions`` counts dishes: each round is set to at most 5
        and the last to what is left. ``max_rounds`` counts clicks of 开始烹饪. 0 means no limit.
        ``max_stars`` (1 to 3) bounds the stacks of chosen ingredients and the stock counted for
        them, and each choice's ``keep`` is taken off that stock; the game's own choice in the
        other slots is left as it is, and so bound by neither.

        A dish without batch controls (below 掌握) cooks 1 a round, so N portions take N rounds;
        each round looks again, and once the controls appear the rounds go back to up to 5.
        ``bar_expected`` is what the account record says of the dish: True at 掌握 or above, False
        below it or unlocked just now, None when not known. The screen decides; only a dish the
        record puts at 掌握 that shows no control stops the run (``batch_bar_missing``).

        With ``track_use`` each round notes in ``run.used`` what each slot gave (``Used``), read
        off the picture the round was started from; ``slot_names`` are the names each slot accepts.
        Without them (the selected dish, whose recipe is not known) the first round matches each
        slot against every ingredient picture, and later rounds only against what it found there:
        the full match runs once, not every round.

        With ``rotate`` (the plan has more ingredients for a chosen slot) ``max_portions`` is the most
        to cook, not what the stock must hold: the chosen ingredients are cooked as far as they go,
        and ``run.spent`` says which slots need another one."""
        stove = self._stove
        run = CookRun()
        use_names: list[Sequence[str]] | None = list(slot_names) if slot_names is not None else None
        if not stove.ready:
            stove.log("缺少自动做菜识别模板（resource/image/cooking/cook_*.png），任务无法启动。")
            run.stop_reason = "missing_templates"
            return run
        tier = normalize_cook_max_quality(max_quality)
        plans = [SlotPlan(choice) for choice in choices]
        uses = {name: sum(1 for plan in plans if plan.choice.name == name) for name in {p.choice.name for p in plans}}
        for plan in plans:
            plan.shared = uses[plan.choice.name] > 1  # one stack feeds two slots: refill through the list
        cooked = 0  # portions cooked in this call, counted for the stock limit
        stock_limit: int | None = None  # portions the chosen ingredients allow, without a portion target
        stale = 0  # checks in a row whose picture went stale before the click
        bare: bool | None = None  # whether the last round with a limited batch had no batch control
        untracked: set[int] = set()  # slots (-1: the batch) whose use was not noted, said once
        if wait_for_menu and not self._wait_for_menu(run, tier, screenshots, mask_uid):
            return run
        while True:
            self._check_stop()
            if max_rounds > 0 and run.rounds >= max_rounds:
                run.stop_reason = "max_rounds_reached"
                break
            if max_portions > 0 and run.portions >= max_portions:
                run.stop_reason = "portions_reached"
                break
            left = portions_left(target=max_portions, done=run.portions)
            want = round_cap(left) if left is not None else None  # the round's cap: up to 5, the last what is left
            if plans:
                ready = self._prepare_choices(run, plans, tier, max_portions, cooked, stock_limit,
                                              stop_when_daily_full, max_stars, bar_expected, rotate)
                if ready is not None and stock_limit is None and (max_portions <= 0 or rotate):
                    stock_limit = _stock_limit(plans)
            else:
                ready = self._prepare(run, tier, auto_max, stop_when_daily_full, want, bar_expected=bar_expected)
            if ready is None:
                break
            if ready.batch is not None and ready.bare != bare:
                if ready.bare:
                    stove.log("画面上没有数量条：这道菜熟练度没到「掌握」，每次开火只做 1 份，按 1 份计数。")
                elif bare:
                    stove.log("数量条出现了（熟练度到了「掌握」），之后每轮按数量条调份数，最多 5 份。")
                elif bar_expected is False:
                    stove.log("料理记录里这道菜还没到「掌握」，画面上却有数量条，按数量条上的份数做。")
                bare = ready.bare
            command = stove.start(ready.observation, ready.button)
            if command.stale:
                # The picture went stale after the check (focus, another input): check again.
                stale += 1
                if stale > STALE_RECHECKS:
                    run.stop_reason = "start_stale"
                    stove.log(f"开火前画面一直在变（切换窗口或有别的输入），没有点击「开始烹饪」（已完成 {run.rounds} 轮），"
                              "自动做菜安全停止。")
                    break
                stove.log("确认之后画面已经过期（切换了窗口或有别的输入），重新检查后再点击「开始烹饪」。")
                continue
            stale = 0
            if not self._round(run, ready, command, screenshots, mask_uid):
                break
            # The batch read off the bar on the last picture before the click; None: not limited.
            done = ready.batch or 0
            cooked += done
            for plan in plans:
                plan.left -= done
            if ready.batch is not None:
                run.portions += done
            if track_use:
                found = self._note_use(run, ready, plans, use_names, untracked)
                if use_names is None and found:
                    # A slot read as nothing keeps the full match: it may read next time.
                    use_names = [(name,) if name else () for name in found]
            if progress is not None:
                progress(run)
        return run

    def _note_use(self, run: CookRun, ready: _Ready, plans: Sequence[SlotPlan],
                  names: Sequence[Sequence[str]] | None, untracked: set[int]) -> list[str | None]:
        """Note what the round just cooked took: one unit a dish from each slot, of the ingredient
        the slot showed on the picture the round was started from. The dishes are the batch read
        before the click, or read off that picture now when the batch was not limited. A slot or
        a batch that does not read is left out, and said once. Returns what each slot showed
        (None where it did not read; empty when nothing was read)."""
        slots = self.slots
        if slots is None:
            return []
        dishes = ready.batch
        if dishes is None:
            batch = self._stove.batch(ready.observation, ready.button)
            dishes = batch.count if batch.state in ("read", "none") else None
        if not dishes:
            if -1 not in untracked:
                untracked.add(-1)
                self._stove.log("这一轮的份数没读出来，用掉的食材没有记进库存记录。")
            return []
        chosen = {plan.choice.index: plan for plan in plans}
        shown = slots.shown(ready.observation, names)
        for seen in shown:
            name = seen.name
            if name is None:
                if seen.index not in untracked:
                    untracked.add(seen.index)
                    self._stove.log(f"第 {seen.index + 1} 格的食材认不准，这一格用掉的没有记进库存记录。")
                continue
            plan = chosen.get(seen.index)
            stars = plan.stack[0] if plan is not None and plan.stack is not None and plan.choice.name == name else None
            run.used.append(Used(name, seen.rank, stars, dishes))
        return [seen.name for seen in shown]

    def _prepare_choices(self, run: CookRun, plans: Sequence[SlotPlan], tier: str, max_portions: int, cooked: int,
                         stock_limit: int | None, daily_full_stops: bool, max_stars: int = 3,
                         bar_expected: bool | None = None, rotate: bool = False) -> _Ready | None:
        """One round with chosen ingredients: fill each chosen slot (refusing more portions than
        the stock holds), set the batch to what they hold, then the usual checks, the chosen
        slots among them. The round's cap is the least of what is left to cook, what the slots
        hold and ``MAX_BATCH``, and 1 when the cooking screen shows no batch control (a cook
        makes 1 then, so each slot needs 1). Returns what ``_prepare`` returns."""
        stove = self._stove
        max_rank = QUALITY_RANK[tier]
        left = portions_left(target=max_portions, done=run.portions, stock_limit=stock_limit, cooked=cooked)
        if rotate and left is not None and stock_limit is not None:
            left = min(left, stock_limit - cooked)
        if left is not None and left <= 0:
            run.stop_reason = "ingredients_exhausted"
            if rotate:
                run.spent = slots_out(_slots(plans), {plan.choice.name: plan.first - cooked * _uses(plans, plan)
                                                      for plan in plans})
            else:
                stove.log(f"指定的食材已用完（共完成 {run.rounds} 轮）。")
            return None
        want = round_cap(left)
        if want > 1 and self._without_bar():
            want = 1  # the checks before the click still confirm it on two pictures
        units = []
        budget: dict[str, int] = {}  # usable units read this round, by ingredient
        for plan in plans:
            uses = _uses(plans, plan)
            need = (left * uses, left) if max_portions > 0 and left is not None and not rotate else None
            if plan.shared:
                plan.stack = None
            slots = self.slots
            if slots is None:
                placed, problem = 0, "缺少食材图标，无法指定食材"
            else:
                placed, problem = slots.prepare(plan, want, max_rank, need, max_stars, uses=uses, budget=budget)
            if problem is not None and rotate and plan.out:
                run.stop_reason = "ingredients_exhausted"
                run.notes.append(problem)
                run.spent = slots_out(_slots(plans), {plan.choice.name: plan.stock or 0})
                stove.log(f"第 {plan.choice.index + 1} 格：{problem}。")
                return None
            if problem is not None:
                run.stop_reason = "ingredient_choice_failed"
                run.notes.append(problem)
                stove.log(f"指定食材没有完成：{problem}。这道菜不再继续做（已完成 {run.rounds} 轮）。")
                return None
            units.append(placed)
        if (max_portions <= 0 or rotate) and stock_limit is None:
            for plan in plans:
                plan.first = plan.stock or 0
            # The first round: no more than the stock read allows, before the batch is set.
            units.append(_stock_limit(plans))
        batch = round_cap(left, *units)
        if batch <= 0:
            run.stop_reason = "ingredients_exhausted"
            return None
        return self._prepare(run, tier, False, daily_full_stops, batch, plans, bar_expected)

    def _without_bar(self) -> bool:
        """The cooking screen shows 开始烹饪 without any batch control, on one picture."""
        stove = self._stove
        observation = stove.observe()
        button = stove.button(observation)
        return button is not None and stove.batch(observation, button).state == "none"


def _uses(plans: Sequence[SlotPlan], plan: SlotPlan) -> int:
    """How many of the dish's slots ``plan``'s ingredient is chosen for."""
    return sum(1 for other in plans if other.choice.name == plan.choice.name)


def _slots(plans: Sequence[SlotPlan]) -> list[tuple[int, str]]:
    return [(plan.choice.index, plan.choice.name) for plan in plans]


def _stock_limit(plans: Sequence[SlotPlan]) -> int:
    """Portions the chosen ingredients allow, from the stock read for them: each portion takes
    one unit from every slot it is chosen for."""
    return portions_from_stock((plan.stock, _uses(plans, plan)) for plan in plans)
