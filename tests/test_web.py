"""003 真实视频源接入与 Web 实时画面、016 配置界面 —— 验收测试。

对应任务验收标准：
- 003 页面显示真实画面；摄像头不可达时标记离线；两条链路解耦
- 016 界面显示模型服务地址及内外网标注；裁剪开关生效；API Key 不回显
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.domain import Detection, Frame
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.nl import RuleDrafter
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore
from llm_ipc_monitor.web import Runtime, create_app


class ScriptedText:
    def __init__(self, reply: str) -> None:
        self._reply = reply

    def complete(self, system: str, user: str) -> str:
        return self._reply


def runtime(tmp_path: Path, *, online: bool = True, reply: str | None = None) -> Runtime:
    frames = [Frame(data=b"\xff\xd8jpeg", timestamp=float(i)) for i in range(3)]
    hub = FrameHub(FakeVideoSource(frames, online=online))
    drafter = (
        (lambda kind: RuleDrafter(ScriptedText(reply), kind=kind))  # type: ignore[arg-type]
        if reply is not None
        else None
    )
    return Runtime(
        config=MonitorConfig(),
        hub=hub,
        store=TaskStore(tmp_path / "tasks.json"),
        drafter=drafter,
    )


def client(tmp_path: Path, **kwargs: object) -> TestClient:
    return TestClient(create_app(runtime(tmp_path, **kwargs)))  # type: ignore[arg-type]


class Test页面:
    def test_首页可访问(self, tmp_path: Path) -> None:
        response = client(tmp_path).get("/")
        assert response.status_code == 200
        assert "llm-ipc-monitor" in response.text


class Test状态:
    def test_摄像头在线(self, tmp_path: Path) -> None:
        data = client(tmp_path, online=True).get("/api/status").json()
        assert data["video_online"] is True

    def test_摄像头离线(self, tmp_path: Path) -> None:
        data = client(tmp_path, online=False).get("/api/status").json()
        assert data["video_online"] is False

    def test_未恢复任务数量(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        rt.store.upsert(
            Task(
                id="t1",
                rule=__import__("llm_ipc_monitor.rules", fromlist=["Rule"]).Rule(
                    name="黑猫", kind="object", prompt="p"
                ),
                duration_seconds=3600.0,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        rt.store.mark_restart()
        data = TestClient(create_app(rt)).get("/api/status").json()
        assert data["unrecovered"] == 1


class Test配置界面:
    def test_初始未填写地址(self, tmp_path: Path) -> None:
        data = client(tmp_path).get("/api/config").json()
        assert data["model_base_url"] is None
        assert data["model_endpoint_class"] == "unknown"

    def test_填写内网地址后标注为内网(self, tmp_path: Path) -> None:
        api = client(tmp_path)
        api.post("/api/config", json={"model_base_url": "http://192.168.1.10:8091/v1"})
        data = api.get("/api/config").json()
        assert data["model_endpoint_class"] == "intranet"

    def test_填写外网地址后标注为外网(self, tmp_path: Path) -> None:
        api = client(tmp_path)
        api.post("/api/config", json={"model_base_url": "https://8.8.8.8/v1"})
        assert api.get("/api/config").json()["model_endpoint_class"] == "extranet"

    def test_外网地址不被拦截(self, tmp_path: Path) -> None:
        response = client(tmp_path).post(
            "/api/config", json={"model_base_url": "https://8.8.8.8/v1"}
        )
        assert response.status_code == 200

    def test_裁剪开关可开启(self, tmp_path: Path) -> None:
        api = client(tmp_path)
        api.post("/api/config", json={"crop_before_send": True})
        assert api.get("/api/config").json()["crop_before_send"] is True

    def test_密钥不回显(self, tmp_path: Path) -> None:
        api = client(tmp_path)
        api.post("/api/config", json={"model_api_key": "super-secret"})
        body = api.get("/api/config").text
        assert "super-secret" not in body
        assert api.get("/api/config").json()["has_model_api_key"] is True

    def test_非法配置被拒绝(self, tmp_path: Path) -> None:
        response = client(tmp_path).post("/api/config", json={"poll_interval_seconds": -1})
        assert response.status_code == 422

    def test_未知字段被拒绝(self, tmp_path: Path) -> None:
        response = client(tmp_path).post("/api/config", json={"camera_url": "rtsp://x"})
        assert response.status_code == 422


class Test创建监测:
    def _supported(self) -> str:
        return json.dumps(
            {
                "supported": True,
                "rule": {"name": "黑猫", "prompt": "a black cat"},
            },
            ensure_ascii=False,
        )

    def _rejected(self) -> str:
        return json.dumps(
            {
                "supported": False,
                "reason": "需要区域划定，一期不支持",
                "alternatives": ["监测整幅画面里是否有猫"],
            },
            ensure_ascii=False,
        )

    def test_一句话创建任务(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._supported())
        data = api.post(
            "/api/tasks", json={"description": "监测一只黑色的猫", "kind": "object"}
        ).json()
        assert data["created"] is True

    def test_监测类型由请求显式指定(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._supported())
        api.post("/api/tasks", json={"description": "x", "kind": "situation"})
        task = api.get("/api/tasks").json()["tasks"][0]
        assert task["kind"] == "situation"

    def test_非法监测类型被拒绝(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._supported())
        response = api.post("/api/tasks", json={"description": "x", "kind": "auto"})
        assert response.status_code == 400

    def test_拒答时不创建任务(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._rejected())
        data = api.post(
            "/api/tasks", json={"description": "只监测左上角", "kind": "object"}
        ).json()
        assert data["created"] is False
        assert api.get("/api/tasks").json()["tasks"] == []

    def test_拒答返回原因与方案(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._rejected())
        data = api.post("/api/tasks", json={"description": "x", "kind": "object"}).json()
        assert data["reason"] == "需要区域划定，一期不支持"
        assert data["alternatives"] == ["监测整幅画面里是否有猫"]

    def test_已有任务在跑时拒绝创建(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._supported())
        api.post("/api/tasks", json={"description": "x", "kind": "object"})
        response = api.post("/api/tasks", json={"description": "y", "kind": "object"})
        assert response.status_code == 409

    def test_未配置模型时给出明确提示(self, tmp_path: Path) -> None:
        response = client(tmp_path).post(
            "/api/tasks", json={"description": "x", "kind": "object"}
        )
        assert response.status_code == 503

    def test_停止任务(self, tmp_path: Path) -> None:
        api = client(tmp_path, reply=self._supported())
        task_id = api.post("/api/tasks", json={"description": "x", "kind": "object"}).json()[
            "task_id"
        ]
        assert api.post(f"/api/tasks/{task_id}/stop").status_code == 200
        assert api.get("/api/tasks").json()["tasks"][0]["state"] == "stopped"

    def test_停止不存在的任务返回404(self, tmp_path: Path) -> None:
        assert client(tmp_path).post("/api/tasks/nope/stop").status_code == 404


class Test帧分发:
    def test_订阅者能收到帧(self) -> None:
        frames = [Frame(data=b"a", timestamp=0.0), Frame(data=b"b", timestamp=1.0)]
        hub = FrameHub(FakeVideoSource(frames))
        stream = hub.subscribe()
        hub.start()
        received: list[bytes] = []
        try:
            for frame in stream:
                received.append(frame.data)
                if len(received) == 2:
                    break
        finally:
            hub.stop()
        assert received == [b"a", b"b"]

    def test_离线状态透传(self) -> None:
        hub = FrameHub(FakeVideoSource([], online=False))
        assert hub.is_online is False


class Test检测框:
    def test_框被写入当前快照(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        rt.set_boxes(
            [Detection(label="cat", confidence=0.9, box=(0.1, 0.2, 0.3, 0.4), track_id=1)]
        )
        assert rt.boxes[0]["label"] == "cat"
        assert rt.boxes[0]["box"] == [0.1, 0.2, 0.3, 0.4]

    def test_新帧整体替换旧框不残留(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        rt.set_boxes(
            [Detection(label="cat", confidence=0.9, box=(0.0, 0.0, 0.2, 0.2), track_id=1)]
        )
        rt.set_boxes(
            [Detection(label="dog", confidence=0.8, box=(0.5, 0.5, 0.7, 0.7), track_id=2)]
        )
        assert len(rt.boxes) == 1
        assert rt.boxes[0]["label"] == "dog"

    def test_无目标时清空不残留(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        rt.set_boxes(
            [Detection(label="cat", confidence=0.9, box=(0.0, 0.0, 0.2, 0.2), track_id=1)]
        )
        rt.set_boxes([])
        assert rt.boxes == []

    def test_每次替换都推进版本号(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        first = rt.boxes_version
        rt.set_boxes([])
        assert rt.boxes_version == first + 1

    def test_停止会话时清空检测框(self, tmp_path: Path) -> None:
        rt = runtime(tmp_path)
        rt.set_boxes(
            [Detection(label="cat", confidence=0.9, box=(0.0, 0.0, 0.2, 0.2), track_id=1)]
        )
        rt.stop_session()
        assert rt.boxes == []


class Test无访问控制:
    def test_接口无需登录即可访问(self, tmp_path: Path) -> None:
        assert client(tmp_path).get("/api/status").status_code == 200
        assert client(tmp_path).get("/api/config").status_code == 200


@pytest.mark.parametrize("path", ["/api/status", "/api/config", "/api/tasks"])
def test_接口返回_json(tmp_path: Path, path: str) -> None:
    response = client(tmp_path).get(path)
    assert response.headers["content-type"].startswith("application/json")
