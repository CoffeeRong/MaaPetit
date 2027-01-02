"""The desktop host supplies the task group for this agent process."""

import json
import os
from typing import Any


def run_plan() -> dict[str, Any] | None:
    try:
        plan = json.loads(os.environ.get("PI_MAAPETIT_RUN_PLAN", "null"))
    except ValueError:
        return None
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        return None
    return plan


def standalone_entry() -> str | None:
    plan = run_plan()
    entries = plan.get("entries") if plan is not None else None
    if isinstance(entries, list) and len(entries) == 1 and isinstance(entries[0], str):
        return entries[0]
    return None
