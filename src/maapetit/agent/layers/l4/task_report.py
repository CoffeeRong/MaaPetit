"""How a task reports: the file that the page which started it reads while it runs.

``session`` tells the runs apart, ``status`` is ``running`` until one of ``succeeded``, ``failed``
and ``stopped``, ``lines`` is the progress shown to the player. What else is in it each task says itself (``found``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from maapetit.agent.file_io import file_error_reason, write_json
from maapetit.agent.layers.l3.failure import MacroFailed
from maapetit.agent.layers.task import Task
from maapetit.agent.message_log import write_message
from maapetit.agent.navigation.models import GameWindowClosed
from maapetit.agent.task_control import TaskStopped

MAX_LINES = 120


class TaskReport:
    """Every note rewrites the file, so the client can show progress."""

    def __init__(self, label: str, session: str, path: Path):
        self.label = label
        self._session = session
        self._path = path
        self._status = "running"
        self._lines: list[str] = []

    def found(self) -> dict[str, Any]:
        """What this task has found or done so far."""
        return {}

    def note(self, text: str) -> None:
        self.publish(text, required=False)

    def finish(self, status: str, text: str) -> None:
        self._status = status
        self.publish(text, required=True)

    def publish(self, text: str, *, required: bool) -> None:
        self._lines.append(text)
        write_message(f"{self.label} · {text}", None)  # kept for the log export even if the client goes away
        try:
            write_json(self._path, {"session": self._session, "status": self._status,
                                    "lines": self._lines[-MAX_LINES:], **self.found()})
        except OSError as error:
            # The client had the file open the whole time: the next note writes it again.
            if isinstance(error, PermissionError) and not required:
                return
            # The failure itself can go into the next report, the log and the exception chain.
            kind = PermissionError if isinstance(error, PermissionError) else OSError
            raise kind(f"无法保存任务报告：{file_error_reason(error)}。") from None


def run_task(task: Task, report: TaskReport, work: Callable[[], str]) -> bool:
    """Do the ``work`` of a task, which returns the last line of a run that worked, and leave a final state
    whatever happens: the client waits for one."""
    label = report.label

    def finish(status: str, text: str) -> None:
        try:
            report.finish(status, text)
        except OSError as error:
            write_message(f"{label}终态写入失败：{error}", None)

    try:
        report.finish("succeeded", work())
        return True
    except TaskStopped as error:
        finish("stopped", str(error).strip() or f"{label}已停止。")
        raise
    except Exception as error:
        # A closed window and a lost connection end here too.
        if not isinstance(error, (GameWindowClosed, MacroFailed)) and _stopped(task):
            finish("stopped", f"{label}已停止。")
            raise TaskStopped(f"{label}已停止。") from error
        finish("failed", str(error))
        task.log(f"{label}失败：{error}")
        return False


def _stopped(task: Task) -> bool:
    try:
        return task.stopped
    except Exception:  # the connection that would tell is the one that broke
        return False
