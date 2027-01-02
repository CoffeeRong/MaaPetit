"""A read-only footprint scan reports observations; only the host updates the account."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from maapetit.agent.footprints.l3.journal import FootprintMacros, Reading
from maapetit.agent.layers.l3.coverage import Part
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.layers.l4.task_params import read_session, refuse_unknown
from maapetit.agent.layers.l4.task_report import run_task
from maapetit.agent.runtime_paths import cache_path
from maapetit.agent.shared.l4.reading import KeptReport
from maapetit.agent.shared.l4.scan_progress import scan_progress

LABEL = "常驻足迹扫描"


def report_path() -> Path:
    return cache_path("footprint-scan.json")


class FootprintReport(KeptReport):
    def __init__(self, session: str, path: Path | None = None):
        super().__init__(LABEL, session, path or report_path())
        self.reading = Reading({}, {}, [])

    def found(self) -> dict[str, Any]:
        r = self.reading
        return {**super().found(), "cards": [asdict(card) for card in r.cards.values()],
                "groups": {str(k): list(v) for k, v in r.groups.items()}, "unclear": r.unclear, "whole": r.whole}


def footprint_scan_task(macros: FootprintMacros, params: Mapping[str, Any]) -> bool:
    try:
        session = read_session(params)
        refuse_unknown(params, ("session", "scan_overlay"))
    except ValueError as error:
        macros.task.log(f"{LABEL}未开始：{error}")
        return False
    report = FootprintReport(session)

    def scan() -> str:
        report.settle_account(macros.task, unread="refuse")
        with scan_progress(macros.task, params) as show:
            report.note("正在打开常驻足迹")
            show("常驻足迹扫描 · 正在打开手册")

            def each(reading: Reading) -> None:
                report.reading = reading
                detail = f"已读 {len(reading.cards)} 张卡片，看到 {len(reading.groups)} 组"
                report.publish(detail, required=True)
                show(f"常驻足迹扫描 · {detail}")

            covered = macros.read_all(each)
            if isinstance(covered, Part):
                macros.task.log(covered.missing)
                result = covered.seen
            else:
                result = covered.all
            report.reading = result
            if not result.cards:
                raise MacroFailed("没有读到完整的足迹卡片，请确认游戏语言为简体中文。")
            status = "已翻到底" if result.whole else "有部分页面未确认，请重扫"
            return f"{LABEL}结束：读到 {len(result.cards)} 张卡片，{status}。"

    return run_task(macros.task, report, scan)
