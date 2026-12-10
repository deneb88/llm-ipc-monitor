"""模型解析失败不再变成 500 —— 回归测试。

事故：max_tokens 设成 256 时，"自然语言转规则"的输出（很长的中文 prompt）
被截断，JSON 解析失败抛 ModelError，create_task 没接住，返回 500。
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app

TRUNCATED = '{"supported": true, "rule": {"name": "黑猫进食或饮水检测", "prompt": "观察画面中的黑猫是否'


class BrokenDrafter:
    """模拟模型输出被截断：解析失败抛 ModelError。"""

    def __init__(self, kind: str) -> None:
        self._kind = kind

    def draft(self, description: str) -> object:
        raise ModelError(f"模型返回的内容无法解析为 JSON（输出被 max_tokens 截断）：{TRUNCATED}")


def client(tmp_path: Path) -> TestClient:
    runtime = Runtime(
        config=MonitorConfig(),
        hub=FrameHub(FakeVideoSource([])),
        store=TaskStore(tmp_path / "tasks.json"),
        drafter=BrokenDrafter,
    )
    return TestClient(create_app(runtime))


class Test解析失败的处理:
    def test_不再返回500(self, tmp_path: Path) -> None:
        response = client(tmp_path).post(
            "/api/tasks", json={"description": "监测黑猫进食", "kind": "object"}
        )
        assert response.status_code != 500

    def test_返回502且说明原因(self, tmp_path: Path) -> None:
        response = client(tmp_path).post(
            "/api/tasks", json={"description": "监测黑猫进食", "kind": "object"}
        )
        assert response.status_code == 502
        detail = response.json()["detail"]
        assert "模型" in detail
        assert "截断" in detail

    def test_失败时不创建任务(self, tmp_path: Path) -> None:
        api = client(tmp_path)
        api.post("/api/tasks", json={"description": "监测黑猫进食", "kind": "object"})
        assert api.get("/api/tasks").json()["tasks"] == []

    def test_失败会写进日志(self, tmp_path: Path) -> None:
        from llm_ipc_monitor.logbus import LOG

        LOG.clear()
        client(tmp_path).post(
            "/api/tasks", json={"description": "监测黑猫进食", "kind": "object"}
        )
        messages = [entry.message for entry in LOG.entries() if entry.source == "task"]
        assert any("解析需求失败" in text for text in messages), messages


class Test截断提示:
    def test_截断时提示调大上限(self) -> None:
        from llm_ipc_monitor.adapters.model import _parse

        try:
            _parse('{"a": "未闭合')
        except ModelError as exc:
            assert "max_tokens" in str(exc)
        else:
            raise AssertionError("应当抛出 ModelError")

    def test_非截断错误不误报(self) -> None:
        from llm_ipc_monitor.adapters.model import _parse

        try:
            _parse("完全不是 JSON")
        except ModelError as exc:
            assert "max_tokens" not in str(exc)
        else:
            raise AssertionError("应当抛出 ModelError")
