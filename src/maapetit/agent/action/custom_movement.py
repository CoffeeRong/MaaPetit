"""Standalone custom movement task: replay configured key presses/wait steps."""
from __future__ import annotations

from maa.custom_action import CustomAction

from maapetit.agent.action.movement_steps import parse_movement_steps, run_movement_steps
from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.task_control import TaskStopped
from maapetit.agent.registration import agent_action


@agent_action("maapetit.custom_movement")
class CustomMovementAction(CustomAction):
    def run(self, context, argv):
        runtime = Runtime(context)
        try:
            params = parse_custom_param(getattr(argv, "custom_action_param", None), "自定义行动参数")
            steps = parse_movement_steps(params)
        except TaskStopped:
            raise
        except ValueError as error:
            runtime.log(f"自定义行动：{error}")
            return False

        task_id = getattr(getattr(argv, "task_detail", None), "task_id", None)
        if not run_movement_steps(runtime, steps, task_id=task_id):
            if not runtime.stopped:
                runtime.log("自定义行动：行动失败，停止任务。")
            return False
        runtime.log(
            "自定义行动：已完成配置的行动。"
            if steps else "自定义行动：未配置行动步骤，未执行任何操作。"
        )
        return True
