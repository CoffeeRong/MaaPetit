"""A failed write can be reported by the next one. No file names in either report or log."""
import errno
from pathlib import Path
import traceback
from types import SimpleNamespace

import pytest

from maapetit.agent.layers.l4 import task_report
from maapetit.agent.task_control import TaskStopped


@pytest.fixture
def run(monkeypatch):
    logs = []
    monkeypatch.setattr(task_report, "write_message", lambda line, _: logs.append(line))
    task = SimpleNamespace(stopped=False, log=logs.append)
    report = task_report.TaskReport("扫描", "sample", Path("private-user/100000001.json"))
    return task, report, logs


@pytest.mark.parametrize("code, success", [(errno.ENOSPC, False), (errno.EACCES, True)])
def test_transient_failure_leaves_the_right_final_status_and_lines(run, monkeypatch, code, success):
    task, report, logs = run
    snapshots = []

    def write(path, data):
        if data["status"] == "running":
            raise OSError(code, "private-user", str(path))
        snapshots.append(data)

    def work():
        report.note("进行中")
        return "完成"

    monkeypatch.setattr(task_report, "write_json", write)
    assert task_report.run_task(task, report, work) is success
    assert len(snapshots) == 1
    assert snapshots[0]["status"] == ("succeeded" if success else "failed")
    assert snapshots[0]["lines"] == ["进行中", "完成" if success else "无法保存任务报告：磁盘空间不足。"]
    assert not any(secret in str(logs) for secret in ("100000001", "private-user"))


@pytest.mark.parametrize("code, reason", [(errno.EACCES, "访问被拒绝"), (errno.EROFS, f"系统错误 {errno.EROFS}")])
def test_required_write_and_failure_to_report_it_both_hide_the_path(run, monkeypatch, code, reason):
    task, report, logs = run

    def refuse(path, _):
        raise OSError(code, "private-user", str(path))

    monkeypatch.setattr(task_report, "write_json", refuse)
    with pytest.raises(OSError, match=reason) as caught:
        report.publish("已读完", required=True)
    assert "100000001" not in "".join(traceback.format_exception(caught.value))
    assert task_report.run_task(task, report, lambda: "完成") is False
    assert any("终态写入失败" in line and reason in line for line in logs)
    assert any("扫描失败" in line and reason in line for line in logs)
    assert not any(secret in str(logs) for secret in ("100000001", "private-user"))


def test_a_locked_destination_keeps_the_permission_error_but_neither_file_name(run, monkeypatch):
    _, report, _ = run

    def locked(path, _):
        error = PermissionError(errno.EACCES, "private-user", "private-user/temp.json")
        error.winerror, error.filename2 = 32, str(path)
        raise error

    monkeypatch.setattr(task_report, "write_json", locked)
    with pytest.raises(PermissionError) as caught:
        report.finish("succeeded", "完成")
    assert str(caught.value) == "无法保存任务报告：被别的程序占用。"
    assert caught.value.filename is None and caught.value.filename2 is None


def test_terminal_write_error_does_not_replace_a_stop(run, monkeypatch):
    task, report, logs = run
    stop = TaskStopped("停止")

    def refuse(path, data):
        assert data["status"] == "stopped"
        raise OSError("private-user")

    def work():
        raise stop

    monkeypatch.setattr(task_report, "write_json", refuse)
    with pytest.raises(TaskStopped) as caught:
        task_report.run_task(task, report, work)
    assert caught.value is stop
    assert "系统未提供错误码" in logs[-1] and "private-user" not in str(logs)
