"""页面关闭自动停止监测 —— 验收测试。

行为要求：
- 最后一个页面关闭后，宽限期到了自动停止监测任务
- 刷新页面（短暂断开再连上）不能误停
- 多标签页时关掉一个不能停
- 可通过配置关闭该行为
"""

from __future__ import annotations

import time
from pathlib import Path

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore
from llm_ipc_monitor.web import Runtime


def make_runtime(tmp_path: Path, **config: object) -> Runtime:
    return Runtime(
        config=MonitorConfig(**config),  # type: ignore[arg-type]
        hub=FrameHub(FakeVideoSource([])),
        store=TaskStore(tmp_path / "tasks.json"),
    )


def running_task() -> Task:
    return Task(
        id="t1",
        rule=Rule(name="黑猫", kind="object", prompt="a black cat"),
        duration_seconds=3600.0,
        started_at=0.0,
        state=TaskState.RUNNING,
    )


class Test默认开启:
    def test_默认开启自动停止(self) -> None:
        assert MonitorConfig().stop_when_no_viewer is True

    def test_默认宽限期为正(self) -> None:
        assert MonitorConfig().viewer_grace_seconds > 0

    def test_宽限期必须为正(self) -> None:
        import pytest

        with pytest.raises(Exception):
            MonitorConfig(viewer_grace_seconds=0)


class Test最后一个页面关闭:
    def test_宽限期到了自动停止任务(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=0.2)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.store.load_all()[0].state is TaskState.STOPPED

    def test_停止后检测框清空(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=0.2)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.boxes == []

    def test_没有运行中任务时不报错(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=0.2)
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.store.load_all() == []


class Test刷新不误停:
    def test_宽限期内重新打开则取消停止(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=1.0)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_left()
        runtime.viewer_joined()
        time.sleep(1.5)
        assert runtime.store.load_all()[0].state is TaskState.RUNNING

    def test_宽限期内没到时间任务仍在跑(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=5.0)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.3)
        assert runtime.store.load_all()[0].state is TaskState.RUNNING


class Test多标签页:
    def test_关掉一个页面不停止(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=0.2)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.store.load_all()[0].state is TaskState.RUNNING

    def test_全部关闭才停止(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path, viewer_grace_seconds=0.2)
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_joined()
        runtime.viewer_left()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.store.load_all()[0].state is TaskState.STOPPED

    def test_计数不会变成负数(self, tmp_path: Path) -> None:
        runtime = make_runtime(tmp_path)
        runtime.viewer_left()
        runtime.viewer_left()
        assert runtime.viewer_count == 0


class Test可关闭:
    def test_配置关闭后不自动停止(self, tmp_path: Path) -> None:
        runtime = make_runtime(
            tmp_path, stop_when_no_viewer=False, viewer_grace_seconds=0.2
        )
        runtime.store.upsert(running_task())
        runtime.viewer_joined()
        runtime.viewer_left()
        time.sleep(0.5)
        assert runtime.store.load_all()[0].state is TaskState.RUNNING


class Test页面包含存在连接:
    def test_首页建立了存在连接(self, tmp_path: Path) -> None:
        from fastapi.testclient import TestClient

        from llm_ipc_monitor.web import create_app

        runtime = make_runtime(tmp_path)
        html = TestClient(create_app(runtime)).get("/").text
        assert "/ws/presence" in html
