"""Independent, opt-in island jobs. Do not wrap or start a legacy task."""
from __future__ import annotations

from maa.custom_action import CustomAction

from maapetit.agent.next.l1.runtime_adapter import patrol_inputs
from maapetit.agent.next.l2.nav_localizer import NavPerceptionBus
from maapetit.agent.next.l2.nav_perception import LoggingTools
from maapetit.agent.next.l3.nav_executors import NavLiveDriver, ReversibleCamera
from maapetit.agent.next.l3.station import LoggingJob
from maapetit.agent.next.l4.nav_executor import run_map_patrol
from maapetit.agent.registration import agent_action


@agent_action("maapetit.island_logging")
class IslandLoggingAction(CustomAction):
    def run(self, context, argv):
        lease, controls = patrol_inputs(context)
        bus = NavPerceptionBus(lease)
        return run_map_patrol(NavLiveDriver(bus), "logging", LoggingJob(LoggingTools(controls), ReversibleCamera(bus)))
