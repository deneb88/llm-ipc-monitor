"""摄像头清单与切换 —— 验收测试。

对应需求：
1. 保存摄像头配置，一次添加多台
2. 启动时或运行中选一台用
3. 地址含凭据，对外接口必须脱敏
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.cameras import Camera, CameraStore, mask_url
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub, NullVideoSource
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore
from llm_ipc_monitor.web import Runtime, create_app

URL_A = "rtsp://admin:secret-a@192.168.1.10:554/Streaming/Channels/102"
URL_B = "rtsp://admin:secret-b@192.168.1.11:554/Streaming/Channels/102"


class Test清单存储:
    def test_空文件返回空清单(self, tmp_path: Path) -> None:
        assert CameraStore(tmp_path / "cameras.toml").all() == []

    def test_添加后可读回(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name="客厅", url=URL_A))
        assert store.all()[0].name == "客厅"

    def test_地址原样保存(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name="客厅", url=URL_A))
        assert store.all()[0].url == URL_A

    def test_同名覆盖不重复(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name="客厅", url=URL_A))
        store.add(Camera(name="客厅", url=URL_B))
        assert len(store.all()) == 1
        assert store.all()[0].url == URL_B

    def test_批量添加(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add_many([Camera(name="客厅", url=URL_A), Camera(name="门口", url=URL_B)])
        assert len(store.all()) == 2

    def test_按名字取回(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name="客厅", url=URL_A))
        assert store.get("客厅") is not None
        assert store.get("不存在") is None

    def test_删除(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name="客厅", url=URL_A))
        assert store.remove("客厅") is True
        assert store.all() == []

    def test_删除不存在的返回假(self, tmp_path: Path) -> None:
        assert CameraStore(tmp_path / "cameras.toml").remove("不存在") is False

    def test_损坏文件不崩溃(self, tmp_path: Path) -> None:
        path = tmp_path / "cameras.toml"
        path.write_text("这不是 toml = = =", encoding="utf-8")
        assert CameraStore(path).all() == []

    def test_名称里的引号被转义(self, tmp_path: Path) -> None:
        store = CameraStore(tmp_path / "cameras.toml")
        store.add(Camera(name='客厅"测试', url=URL_A))
        assert store.all()[0].name == '客厅"测试'


class Test脱敏:
    def test_密码被遮蔽(self) -> None:
        assert "secret-a" not in mask_url(URL_A)

    def test_用户名被遮蔽(self) -> None:
        assert "admin" not in mask_url(URL_A)

    def test_主机保留(self) -> None:
        assert "192.168.1.10" in mask_url(URL_A)

    def test_无凭据时原样返回(self) -> None:
        assert mask_url("rtsp://192.168.1.10:554/x") == "rtsp://192.168.1.10:554/x"


def runtime_with_cameras(tmp_path: Path) -> Runtime:
    cameras = CameraStore(tmp_path / "cameras.toml")
    cameras.add_many([Camera(name="客厅", url=URL_A), Camera(name="门口", url=URL_B)])
    return Runtime(
        config=MonitorConfig(),
        hub=FrameHub(NullVideoSource()),
        store=TaskStore(tmp_path / "tasks.json"),
        cameras=cameras,
        source_factory=lambda url: FakeVideoSource([]),
        current_camera="客厅",
    )


class Test接口:
    def test_列出摄像头(self, tmp_path: Path) -> None:
        data = TestClient(create_app(runtime_with_cameras(tmp_path))).get("/api/cameras").json()
        assert len(data["cameras"]) == 2

    def test_列表不泄露凭据(self, tmp_path: Path) -> None:
        body = TestClient(create_app(runtime_with_cameras(tmp_path))).get("/api/cameras").text
        assert "secret-a" not in body
        assert "secret-b" not in body

    def test_标出当前摄像头(self, tmp_path: Path) -> None:
        data = TestClient(create_app(runtime_with_cameras(tmp_path))).get("/api/cameras").json()
        assert data["current"] == "客厅"

    def test_新增一台(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        client.post("/api/cameras", json={"name": "阳台", "url": URL_A})
        assert len(client.get("/api/cameras").json()["cameras"]) == 3

    def test_空名称被拒绝(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        assert client.post("/api/cameras", json={"name": "  ", "url": URL_A}).status_code == 400

    def test_批量新增(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        client.post(
            "/api/cameras/batch",
            json={
                "cameras": [
                    {"name": "阳台", "url": URL_A},
                    {"name": "书房", "url": URL_B},
                ]
            },
        )
        assert len(client.get("/api/cameras").json()["cameras"]) == 4

    def test_空批量被拒绝(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        assert client.post("/api/cameras/batch", json={"cameras": []}).status_code == 400

    def test_删除(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        client.delete("/api/cameras/客厅")
        assert len(client.get("/api/cameras").json()["cameras"]) == 1

    def test_删除不存在的返回404(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        assert client.delete("/api/cameras/不存在").status_code == 404


class Test切换:
    def test_切换到另一台(self, tmp_path: Path) -> None:
        runtime = runtime_with_cameras(tmp_path)
        client = TestClient(create_app(runtime))
        client.post("/api/cameras/select", json={"name": "门口"})
        assert runtime.current_camera == "门口"

    def test_切换不存在返回404(self, tmp_path: Path) -> None:
        client = TestClient(create_app(runtime_with_cameras(tmp_path)))
        assert client.post("/api/cameras/select", json={"name": "没有"}).status_code == 404

    def test_切换会停掉正在跑的任务(self, tmp_path: Path) -> None:
        runtime = runtime_with_cameras(tmp_path)
        runtime.store.upsert(
            Task(
                id="t1",
                rule=Rule(name="黑猫", kind="object", prompt="a black cat"),
                duration_seconds=600.0,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        TestClient(create_app(runtime)).post("/api/cameras/select", json={"name": "门口"})
        assert runtime.store.load_all()[0].state is TaskState.STOPPED

    def test_切换后视频源被替换(self, tmp_path: Path) -> None:
        runtime = runtime_with_cameras(tmp_path)
        before = runtime.hub._source
        TestClient(create_app(runtime)).post("/api/cameras/select", json={"name": "门口"})
        assert runtime.hub._source is not before

    def test_删除当前摄像头后清空选择(self, tmp_path: Path) -> None:
        runtime = runtime_with_cameras(tmp_path)
        TestClient(create_app(runtime)).delete("/api/cameras/客厅")
        assert runtime.current_camera is None


class Test无清单时:
    def test_未启用清单时列表为空(self, tmp_path: Path) -> None:
        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(NullVideoSource()),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        assert TestClient(create_app(runtime)).get("/api/cameras").json()["cameras"] == []

    def test_未启用清单时新增返回503(self, tmp_path: Path) -> None:
        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(NullVideoSource()),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        client = TestClient(create_app(runtime))
        assert client.post("/api/cameras", json={"name": "x", "url": URL_A}).status_code == 503


class Test占位视频源:
    def test_占位源永远离线(self) -> None:
        assert NullVideoSource().is_online is False

    def test_占位源不产出帧(self) -> None:
        assert list(NullVideoSource().frames()) == []


class Test页面:
    def test_首页有摄像头面板(self, tmp_path: Path) -> None:
        html = TestClient(create_app(runtime_with_cameras(tmp_path))).get("/").text
        assert 'id="cameraSelect"' in html
        assert "/api/cameras/batch" in html
