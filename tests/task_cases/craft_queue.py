"""「自动制作」: the report, filled in with what the case says was made, and how much the agent takes at once."""

from types import SimpleNamespace
from typing import get_args

from maapetit.agent.crafting.l4.craft_queue import MAX_ORDERS, MAX_WANTED, CraftOrder, CraftPlan, CraftReport, CraftState

MOST = {"kinds": MAX_ORDERS, "count": MAX_WANTED}


def report(params, said):
    assert {line["state"] for line in said["queue"]} == set(get_args(CraftState.__value__))
    seen = SimpleNamespace(crafted=said["crafted"], carried=said["carried"])
    result = CraftReport(CraftPlan(params["session"], tuple(CraftOrder(**line) for line in said["queue"])), seen)
    result.account_certain, result.started_at = said["account_certain"], said["started_at"]
    result.batches = said["batches"]
    return result
