"""Registers ``maapetit.footprint_scan``."""

from __future__ import annotations

from maa.custom_action import CustomAction

from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.layers.l1 import runtime_adapter
from maapetit.agent.footprints.l2.journal import Journal
from maapetit.agent.footprints.l3.journal import FootprintMacros
from maapetit.agent.footprints.l4.footprint_scan import footprint_scan_task
from maapetit.agent.registration import agent_action


def assemble(context) -> FootprintMacros:
    return FootprintMacros(Journal(runtime_adapter.runtime_ops(context)))


@agent_action("maapetit.footprint_scan")
class FootprintScanAction(CustomAction):
    def run(self, context, argv):
        params = parse_custom_param(argv.custom_action_param, "常驻足迹扫描参数")
        return footprint_scan_task(assemble(context), params)
