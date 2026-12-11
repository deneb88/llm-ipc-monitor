"""高级设置页：元数据完整性、覆盖层读写、密钥不回显、离线校验。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import (
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.config_store import load_effective, overlay_path_for
from llm_ipc_monitor.domain import Frame, ModelReply
from llm_ipc_monitor.hub import FrameHub, NullVideoSource
from llm_ipc_monitor.nl import RuleDrafter
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession
from llm_ipc_monitor.settings_meta import extra_fields, missing_fields
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app


def base_file(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text('model_name = "base-model"\n', encoding="utf-8")
    return path


def make_client(tmp_path: Path, *, with_path: bool = True) -> tuple[TestClient, Path]:
    base = base_file(tmp_path)
    runtime = Runtime(
        config=load_effective(base),
        hub=FrameHub(NullVideoSource()),
        store=TaskStore(tmp_path / "tasks.json"),
        config_path=base if with_path else None,
    )
    return TestClient(create_app(runtime)), base


def field(view: dict, name: str) -> dict:
    return next(item for item in view["fields"] if item["name"] == name)


class Test元数据:
    def test_覆盖全部配置项(self) -> None:
        assert missing_fields() == set()

    def test_没有多余配置项(self) -> None:
        assert extra_fields() == set()


class Test设置页:
    def test_页面可访问(self, tmp_path: Path) -> None:
        response = make_client(tmp_path)[0].get("/settings")
        assert response.status_code == 200
        assert "高级设置" in response.text

    def test_主页面有入口链接(self, tmp_path: Path) -> None:
        text = make_client(tmp_path)[0].get("/").text
        assert 'href="/settings"' in text


class Test读取:
    def test_列出全部字段(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path)
        names = {item["name"] for item in client.get("/api/settings").json()["fields"]}
        assert names == set(MonitorConfig.model_fields)

    def test_密钥只报是否已设置(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        base.write_text(
            'model_name = "base-model"\nmodel_api_key = "sk-secret"\n',
            encoding="utf-8",
        )
        view = client.get("/api/settings").json()
        key = field(view, "model_api_key")
        assert key["kind"] == "secret"
        assert key["value"] is None
        assert key["is_set"] is True
        assert "sk-secret" not in str(view)

    def test_摄像头地址不回显(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        base.write_text(
            'camera_url = "rtsp://admin:pw@10.1.2.3:554/s"\n', encoding="utf-8"
        )
        view = client.get("/api/settings").json()
        assert field(view, "camera_url")["value"] is None
        assert "pw@" not in str(view)

    def test_没有配置文件路径时仍可查看(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path, with_path=False)
        view = client.get("/api/settings").json()
        assert view["config_path"] is None
        assert len(view["fields"]) == len(MonitorConfig.model_fields)


class Test保存:
    def test_只写与基准不同的项(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        response = client.post(
            "/api/settings",
            json={"values": {"poll_interval_seconds": 3.0, "model_name": "base-model"}},
        )
        assert response.status_code == 200
        assert response.json()["changed"] == ["poll_interval_seconds"]
        overlay = overlay_path_for(base).read_text(encoding="utf-8")
        assert "poll_interval_seconds = 3.0" in overlay
        assert "model_name" not in overlay

    def test_保存后生效配置更新(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        client.post("/api/settings", json={"values": {"review_on_failure": "accept"}})
        assert load_effective(base).review_on_failure == "accept"

    def test_改回基准值等于撤销覆盖(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        client.post("/api/settings", json={"values": {"retention_days": 7}})
        response = client.post("/api/settings", json={"values": {"retention_days": 30}})
        assert response.json()["changed"] == ["retention_days"]
        assert not overlay_path_for(base).exists()

    def test_密钥留空不修改(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        client.post("/api/settings", json={"values": {"model_api_key": "sk-new"}})
        client.post("/api/settings", json={"values": {"model_api_key": ""}})
        assert load_effective(base).require_secret("model_api_key") == "sk-new"

    def test_覆盖项带标记(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path)
        client.post("/api/settings", json={"values": {"retention_days": 7}})
        view = client.get("/api/settings").json()
        assert field(view, "retention_days")["overridden"] is True
        assert view["overlay_exists"] is True

    def test_非法值被拒绝且不落盘(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        response = client.post(
            "/api/settings", json={"values": {"poll_interval_seconds": -5}}
        )
        assert response.status_code == 400
        assert "poll_interval_seconds" in response.json()["detail"]
        assert not overlay_path_for(base).exists()

    def test_未知字段被拒绝(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path)
        response = client.post("/api/settings", json={"values": {"nope": 1}})
        assert response.status_code == 400

    def test_没有配置文件路径时拒绝保存(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path, with_path=False)
        response = client.post("/api/settings", json={"values": {"retention_days": 7}})
        assert response.status_code == 409


class Test撤销:
    def test_删除覆盖层(self, tmp_path: Path) -> None:
        client, base = make_client(tmp_path)
        client.post("/api/settings", json={"values": {"retention_days": 7}})
        response = client.delete("/api/settings/overrides")
        assert response.json()["deleted"] is True
        assert not overlay_path_for(base).exists()
        assert load_effective(base).retention_days == 30

    def test_没有覆盖时删除也不报错(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path)
        response = client.delete("/api/settings/overrides")
        assert response.status_code == 200
        assert response.json()["deleted"] is False


class CountingModel:
    def __init__(self, reply: ModelReply) -> None:
        self.calls = 0
        self._reply = reply

    def judge(self, frames: object, prompt: str) -> ModelReply:
        self.calls += 1
        return self._reply


def situation_session(poll_interval: float) -> tuple[MonitorSession, CountingModel]:
    model = CountingModel(ModelReply(matched=False, confidence=0.1, description="没有"))
    session = MonitorSession(
        rule=Rule(name="有人吗", kind="situation", prompt="画面里有人吗"),
        video=FakeVideoSource([]),
        detector=_NullDetector(),
        model=model,
        notifier=FakeNotifier(),
        storage=FakeStorage(),
        poll_interval_seconds=poll_interval,
    )
    return session, model


class _NullDetector:
    def detect(self, frame: Frame, query: str) -> list:
        return []


class Test轮询间隔:
    def test_按间隔节流语义判断(self) -> None:
        session, model = situation_session(poll_interval=10.0)
        for timestamp in (0.0, 3.0, 6.0, 10.0, 20.0):
            session.tick(Frame(data=b"", timestamp=timestamp))
        assert model.calls == 3

    def test_零间隔表示不节流(self) -> None:
        session, model = situation_session(poll_interval=0.0)
        for timestamp in (0.0, 3.0, 6.0, 10.0, 20.0):
            session.tick(Frame(data=b"", timestamp=timestamp))
        assert model.calls == 5

    def test_具象监测不受轮询间隔影响(self) -> None:
        from llm_ipc_monitor.adapters import FakeDetector

        detector = FakeDetector({"a cat": []})
        session = MonitorSession(
            rule=Rule(name="猫", kind="object", prompt="a cat"),
            video=FakeVideoSource([]),
            detector=detector,
            model=FakeModelClient({}),
            notifier=FakeNotifier(),
            storage=FakeStorage(),
            poll_interval_seconds=10.0,
        )
        # 检测器是本地调用，逐帧执行；这里只验证不会被节流逻辑误伤
        assert session.tick(Frame(data=b"", timestamp=0.0)) is None


class _ScriptedText:
    def __init__(self, reply: str) -> None:
        self._reply = reply

    def complete(self, system: str, user: str) -> str:
        return self._reply


class Test规则默认冷却:
    def test_模型没给冷却时用配置默认值(self) -> None:
        reply = (
            '{"supported": true, "rule": {"name": "猫", "prompt": "a cat",'
            ' "min_confidence": 0.5, "dwell_seconds": 0}}'
        )
        draft = RuleDrafter(
            _ScriptedText(reply), kind="object", default_cooldown_seconds=42.0
        ).draft("监测一只猫")
        assert draft.rule is not None
        assert draft.rule.cooldown_seconds == 42.0

    def test_模型给了冷却时以模型为准(self) -> None:
        reply = (
            '{"supported": true, "rule": {"name": "猫", "prompt": "a cat",'
            ' "cooldown_seconds": 7}}'
        )
        draft = RuleDrafter(
            _ScriptedText(reply), kind="object", default_cooldown_seconds=42.0
        ).draft("监测一只猫")
        assert draft.rule is not None
        assert draft.rule.cooldown_seconds == 7.0


class Test默认监测时长:
    def test_未指定时长时用配置默认值(self, tmp_path: Path) -> None:
        reply = '{"supported": true, "rule": {"name": "猫", "prompt": "a cat"}}'
        runtime = Runtime(
            config=MonitorConfig(monitor_duration_seconds=1800.0),
            hub=FrameHub(NullVideoSource()),
            store=TaskStore(tmp_path / "tasks.json"),
            drafter=lambda kind: RuleDrafter(_ScriptedText(reply), kind=kind),  # type: ignore[arg-type]
        )
        client = TestClient(create_app(runtime))
        response = client.post(
            "/api/tasks", json={"description": "监测一只猫", "kind": "object"}
        )
        assert response.status_code == 200
        task = runtime.store.load_all()[0]
        assert task.duration_seconds == 1800.0

    def test_状态接口带默认时长(self, tmp_path: Path) -> None:
        client, _ = make_client(tmp_path)
        data = client.get("/api/status").json()
        assert data["default_duration_seconds"] == 3600.0