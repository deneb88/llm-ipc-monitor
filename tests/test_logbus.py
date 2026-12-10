"""日志总线与日志接口 —— 验收测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.logbus import LogBus
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app


class Test日志总线:
    def test_写入后可读回(self) -> None:
        bus = LogBus()
        bus.emit("detector", "检测到 1 个目标", hits=1)
        entries = bus.entries()
        assert len(entries) == 1
        assert entries[0].source == "detector"
        assert entries[0].message == "检测到 1 个目标"

    def test_序号递增(self) -> None:
        bus = LogBus()
        first = bus.emit("a", "一")
        second = bus.emit("b", "二")
        assert second.seq == first.seq + 1

    def test_since只返回新增(self) -> None:
        bus = LogBus()
        bus.emit("a", "一")
        mark = bus.last_seq()
        bus.emit("b", "二")
        assert len(bus.entries(since=mark)) == 1

    def test_since为零返回全部(self) -> None:
        bus = LogBus()
        bus.emit("a", "一")
        bus.emit("b", "二")
        assert len(bus.entries(since=0)) == 2

    def test_容量上限不无限增长(self) -> None:
        bus = LogBus(capacity=10)
        for index in range(50):
            bus.emit("a", str(index))
        assert len(bus.entries()) == 10

    def test_保留最新的条目(self) -> None:
        bus = LogBus(capacity=3)
        for index in range(5):
            bus.emit("a", str(index))
        assert [entry.message for entry in bus.entries()] == ["2", "3", "4"]

    def test_清空(self) -> None:
        bus = LogBus()
        bus.emit("a", "一")
        bus.clear()
        assert bus.entries() == []

    def test_级别与附加数据保留(self) -> None:
        bus = LogBus()
        entry = bus.emit("session", "事件成立", level="warn", target="cat#1")
        assert entry.level == "warn"
        assert entry.data["target"] == "cat#1"


class Test日志接口:
    def _client(self, tmp_path: Path) -> TestClient:
        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        return TestClient(create_app(runtime))

    def test_日志接口返回_json(self, tmp_path: Path) -> None:
        response = self._client(tmp_path).get("/api/logs?since=0")
        assert response.status_code == 200
        assert "entries" in response.json()
        assert "last_seq" in response.json()

    def test_日志条目字段完整(self, tmp_path: Path) -> None:
        client = self._client(tmp_path)
        client.get("/api/logs?since=0")
        entries = client.get("/api/logs?since=0").json()["entries"]
        for entry in entries:
            assert {"seq", "timestamp", "level", "source", "message"} <= entry.keys()

    def test_日志接口不泄露凭据(self, tmp_path: Path) -> None:
        runtime = Runtime(
            config=MonitorConfig(model_api_key="super-secret"),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        body = TestClient(create_app(runtime)).get("/api/logs?since=0").text
        assert "super-secret" not in body


class Test页面包含日志面板:
    def test_首页有终端面板(self, tmp_path: Path) -> None:
        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        html = TestClient(create_app(runtime)).get("/").text
        assert 'id="term"' in html
        assert 'id="termBody"' in html
        assert "/ws/logs" in html
