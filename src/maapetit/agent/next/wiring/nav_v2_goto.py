"""Navigation V2 独立开发者任务装配入口（``maapetit.nav_v2_goto``）。

仅做依赖装配：构造 L1 ``RuntimeNavInput`` → L2 ``NavPerceptionBus`` → L3 ``NavLiveDriver`` → 调用 L4 ``run_nav_v2_goto``。
"""
from __future__ import annotations

from maa.custom_action import CustomAction

from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.next.l1.runtime_adapter import runtime_nav_input
from maapetit.agent.next.l2.nav_localizer import NavPerceptionBus
from maapetit.agent.next.l3.nav_executors import NavLiveDriver
from maapetit.agent.next.l4.nav_executor import run_desktop_route, run_nav_v2_goto
from maapetit.agent.registration import agent_action


def _opt_float(raw: object) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return None
    return None


@agent_action("maapetit.island_route")
class IslandRouteAction(CustomAction):
    """Desktop routes accept only their session ID, never a free-form test destination."""

    def run(self, context, argv):
        try:
            params = parse_custom_param(getattr(argv, "custom_action_param", None), "岛屿地图路线")
        except ValueError:
            return False
        if set(params) != {"route_session"}:
            return False
        session = params["route_session"]
        if not isinstance(session, str) or not session.strip() or session != session.strip():
            return False
        driver = NavLiveDriver(NavPerceptionBus(runtime_nav_input(context)))
        return run_desktop_route(driver, session).succeeded


@agent_action("maapetit.nav_v2_goto")
class NavV2GotoAction(CustomAction):
    """Navigation V2 全自动寻路实机 / 离线预演独立开发者动作。"""

    def run(self, context, argv):
        params = parse_custom_param(getattr(argv, "custom_action_param", None), "Navigation V2 定点寻路参数")
        lease = runtime_nav_input(context)
        bus = NavPerceptionBus(lease)
        driver = NavLiveDriver(bus)
        if params.get("route_session"):
            return run_desktop_route(driver, str(params["route_session"])).succeeded
        res = run_nav_v2_goto(
            driver,
            mode=str(params.get("mode") or "live"),
            island_id=str(params.get("island_id") or ""),
            target_x=_opt_float(params.get("target_x")),
            target_y=_opt_float(params.get("target_y")),
            start_x=_opt_float(params.get("start_x")),
            start_y=_opt_float(params.get("start_y")),
            north_reset=bool(params.get("north_reset", False)),
            anchor_meters=float(_opt_float(params.get("anchor_meters")) or 25.0),
            travel_mode=str(params.get("travel_mode") or "walk"),
        )
        return res.succeeded


__all__ = ["IslandRouteAction", "NavV2GotoAction"]
