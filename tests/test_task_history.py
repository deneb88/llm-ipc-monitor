"""监测任务的停止、历史与恢复 —— 验收测试。

对应需求：
1. 有明确的停止监测任务按钮（接口层：停止后状态变已停止、会话停掉）
2. 有历史任务记录
3. 历史任务可以点恢复，恢复后重新跑起来
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeDetector, FakeModelClient, FakeNotifier, FakeStorage
from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore
from llm_ipc_monitor.web import Runtime, create_app


def make_task(state: TaskState, name: str = "黑猫监测") -> Task:
    return Task(
        id=f"task-{name}",
        rule=Rule(name=name, kind="object", prompt="a black cat"),
        duration_seconds=600.0,
        started_at=1000.0,
        state=state,
    )


def runtime(tmp_path: Path, tasks: list[Task], camera: str | None = "cam") -> Runtime:
    store = TaskStore(tmp_path / "tasks.json")
    for task in tasks:
        store.upsert(task)

    def session_factory(rule, duration, box_sink):  # type: ignore[no-untyped-def]
        return MonitorSession(
            rule=rule,
            video=FakeVideoSource([]),
            detector=FakeDetector({}),
            model=FakeModelClient({}),
            notifier=FakeNotifier(),
            storage=FakeStorage(),
            duration_seconds=duration,
            box_sink=box_sink,
        )

    return Runtime(
        config=MonitorConfig(),
        hub=FrameHub(FakeVideoSource([])),
        store=store,
        session_factory=session_factory,
        current_camera=camera,
    )


class Test历史记录:
    def test_列出全部任务(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING, "A"), make_task(TaskState.STOPPED, "B")])
        data = TestClient(create_app(rt)).get("/api/tasks").json()
        assert len(data["tasks"]) == 2

    def test_任务含名称与类型标签(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        task = TestClient(create_app(rt)).get("/api/tasks").json()["tasks"][0]
        assert task["name"] == "黑猫监测"
        assert task["kind_label"] == "具象监测"

    def test_状态有中文标签(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        task = TestClient(create_app(rt)).get("/api/tasks").json()["tasks"][0]
        assert task["state_label"] == "已停止"

    def test_未恢复任务有独立标签(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.UNRECOVERED)])
        task = TestClient(create_app(rt)).get("/api/tasks").json()["tasks"][0]
        assert task["state_label"] == "未恢复"

    def test_任务含查询描述(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        task = TestClient(create_app(rt)).get("/api/tasks").json()["tasks"][0]
        assert task["prompt"] == "a black cat"


class Test停止:
    def test_停止后状态变为已停止(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/stop")
        assert rt.store.load_all()[0].state is TaskState.STOPPED

    def test_停止后会话被清掉(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        rt.start_session(Rule(name="x", kind="object", prompt="p"), None)
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/stop")
        assert rt.runner is None

    def test_停止后可以再创建任务(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        client = TestClient(create_app(rt))
        client.post("/api/tasks/task-黑猫监测/stop")
        assert rt.store.can_start() is True

    def test_停止不存在的任务返回404(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [])
        assert TestClient(create_app(rt)).post("/api/tasks/nope/stop").status_code == 404

    def test_停止已停止的任务返回404(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        assert (
            TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/stop").status_code == 404
        )


class Test恢复:
    def test_恢复后状态变为运行中(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/restore")
        assert rt.store.load_all()[0].state is TaskState.RUNNING

    def test_恢复后会话启动(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/restore")
        assert rt.runner is not None

    def test_恢复保留原规则(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/restore")
        assert rt.store.load_all()[0].rule.prompt == "a black cat"

    def test_恢复保留原时长(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/restore")
        assert rt.store.load_all()[0].duration_seconds == 600.0

    def test_恢复会重置开始时间(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).post("/api/tasks/task-黑猫监测/restore")
        assert rt.store.load_all()[0].started_at > 1000.0

    def test_未恢复任务也能恢复(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.UNRECOVERED)])
        assert (
            TestClient(create_app(rt))
            .post("/api/tasks/task-黑猫监测/restore")
            .status_code
            == 200
        )

    def test_已有任务在跑时不能恢复(self, tmp_path: Path) -> None:
        rt = runtime(
            tmp_path, [make_task(TaskState.RUNNING, "A"), make_task(TaskState.STOPPED, "B")]
        )
        assert TestClient(create_app(rt)).post("/api/tasks/task-B/restore").status_code == 409

    def test_恢复正在跑的任务返回409(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        assert (
            TestClient(create_app(rt))
            .post("/api/tasks/task-黑猫监测/restore")
            .status_code
            == 409
        )

    def test_没选摄像头时不能恢复(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)], camera=None)
        assert (
            TestClient(create_app(rt))
            .post("/api/tasks/task-黑猫监测/restore")
            .status_code
            == 409
        )

    def test_恢复不存在的任务返回404(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [])
        assert TestClient(create_app(rt)).post("/api/tasks/nope/restore").status_code == 404


class Test删除:
    def test_删除历史任务(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).delete("/api/tasks/task-黑猫监测")
        assert rt.store.load_all() == []

    def test_删除不存在的返回404(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [])
        assert TestClient(create_app(rt)).delete("/api/tasks/nope").status_code == 404

    def test_删除运行中的任务会停掉会话(self, tmp_path: Path) -> None:
        """否则会话变孤儿：继续检测、继续发通知，但列表里已经找不到它。"""
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        rt.start_session(Rule(name="黑猫监测", kind="object", prompt="a black cat"), None)
        assert rt.runner is not None
        TestClient(create_app(rt)).delete("/api/tasks/task-黑猫监测")
        assert rt.runner is None

    def test_删除运行中的任务后检测框清空(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.RUNNING)])
        rt.start_session(Rule(name="黑猫监测", kind="object", prompt="a black cat"), None)
        TestClient(create_app(rt)).delete("/api/tasks/task-黑猫监测")
        assert rt.boxes == []

    def test_删除已停止的任务不影响会话(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        TestClient(create_app(rt)).delete("/api/tasks/task-黑猫监测")
        assert rt.store.load_all() == []


class Test页面:
    def test_首页有任务面板与按钮(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path, [make_task(TaskState.STOPPED)])
        html = TestClient(create_app(rt)).get("/").text
        assert 'id="taskList"' in html
        assert "停止" in html
        assert "恢复" in html
        assert "/restore" in html
