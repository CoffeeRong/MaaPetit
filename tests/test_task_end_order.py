"""Check the ordering that the desktop runner relies on for account records.

The host consumes a scan report in on_task_ended before starting the next task. The runner
waits for the queue to drain (finished_segment in maapetit-maa) before returning results.
In Maa 6 an individual job.done can already be true while the listener is still working.

A task out of the queue has the session under which it reports from the host, which sees in its node that it takes one
(``session.rs`` in ``maapetit-maa``): how the framework gives a node is asked here as well.
"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import pytest

QUEUE = ("scan", "fails", "cook")


def run_queue() -> list[str]:
    """Run three tasks, with a listener that takes its time at the end of each, and tell what happened in which order."""
    import numpy as np
    from maa.controller import CustomController
    from maa.custom_action import CustomAction
    from maa.resource import Resource
    from maa.tasker import Tasker, TaskerEventSink

    events: list[str] = []

    def nothing(*_):
        return True

    class NoGame(CustomController):
        connect = start_app = stop_app = click = swipe = nothing
        touch_down = touch_move = touch_up = click_key = input_text = key_down = key_up = nothing

        def request_uuid(self):
            return "no game"

        def screencap(self):
            return np.zeros((720, 1280, 3), np.uint8)

    class Work(CustomAction):
        def run(self, context, argv):
            events.append(f"{argv.node_name} works")
            return argv.node_name != "fails"

    class Host(TaskerEventSink):
        def on_raw_notification(self, tasker, msg, details):
            if msg in ("Tasker.Task.Succeeded", "Tasker.Task.Failed"):
                time.sleep(0.1)  # whoever does not wait gets ahead
                events.append(f"{details['entry']} is seen to")

    resource, controller, tasker = Resource(), NoGame(), Tasker()
    resource.register_custom_action("work", Work())
    controller.post_connection().wait()
    tasker.bind(resource, controller)
    tasker.add_sink(Host())
    quick = {"recognition": "DirectHit", "action": "Custom", "custom_action": "work", "pre_delay": 0, "post_delay": 0}
    jobs = [tasker.post_task(name, {name: quick}) for name in QUEUE]

    while tasker.running:
        time.sleep(0.002)
    events.append("queue ended")
    for job in jobs:
        assert job.done
    return events


def takes_a_session() -> dict[str, bool]:
    """Of a node that says so, and of others, whether the host sees it."""
    from maa.resource import Resource

    params = {"scan": {"session": ""}, "mail": {}, "sleep": None}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as bundle:
        (Path(bundle) / "pipeline").mkdir()
        nodes = {name: {"action": "Custom", "custom_action": "work", **({} if given is None else {"custom_action_param": given})} for name, given in params.items()}
        (Path(bundle) / "pipeline" / "nodes.json").write_text(json.dumps(nodes), encoding="utf-8")
        resource = Resource()
        assert resource.post_bundle(bundle).wait().succeeded
        said = {name: resource.get_node_data(name)["action"]["param"]["custom_action_param"] for name in params}
    return {name: isinstance(given, dict) and "session" in given for name, given in said.items()}


@pytest.fixture(scope="module")
def asked() -> dict:
    pytest.importorskip("maa")
    # The tests have the framework loaded as the agent does, and that has no tasker of its own.
    run = subprocess.run([sys.executable, "-X", "utf8", __file__], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True)
    return json.loads(run.stdout.splitlines()[-1])


def test_the_host_sees_in_the_node_whether_its_task_takes_a_session(asked):
    assert asked["takes a session"] == {"scan": True, "mail": False, "sleep": False}


def test_host_finishes_each_report_before_next_task_and_before_queue_drains(asked):
    assert asked["events"] == [
        *(f"{name} {what}" for name in QUEUE for what in ("works", "is seen to")),
        "queue ended",
    ]


if __name__ == "__main__":
    # Its log goes nowhere: a folder named ``debug`` here would be the project's own.
    from maa.tasker import Tasker

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        Tasker.set_log_dir(Path(folder))
        print(json.dumps({"events": run_queue(), "takes a session": takes_a_session()}, ensure_ascii=False), flush=True)
