"""通知截图为整幅画面 + 检测框；运行状态标记 —— 验收测试。

对应需求：
1. 通知推送整幅画面并在检测目标周围画框，而不是裁剪出的一小块
2. 运行中要有明显标记：任务名、任务类型
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from llm_ipc_monitor.adapters import FakeNotifier
from llm_ipc_monitor.adapters.imagehost import ImageNotifier
from llm_ipc_monitor.crop import annotate_boxes
from llm_ipc_monitor.domain import Event, Frame


def jpeg(width: int = 400, height: int = 200) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (20, 20, 20)).save(buffer, format="JPEG")
    return buffer.getvalue()


def event(*, boxes: tuple[tuple[float, float, float, float], ...]) -> Event:
    return Event(
        rule_name="盆栽监测",
        timestamp=1.0,
        confidence=0.9,
        description="a potted plant",
        target_id="a potted plant#1",
        frame=Frame(data=jpeg(), timestamp=1.0),
        box=boxes[0] if boxes else None,
        boxes=boxes,
    )


class RecordingHost:
    def __init__(self) -> None:
        self.uploaded: list[bytes] = []

    def upload(self, data: bytes, key: str) -> str:
        self.uploaded.append(data)
        return f"https://host.example.invalid/{key}"


class Test整幅画面画框:
    def test_推送的是整幅画面而非裁剪(self) -> None:
        payload = annotate_boxes(jpeg(400, 200), ((0.1, 0.1, 0.3, 0.4),))
        with Image.open(io.BytesIO(payload)) as image:
            assert image.size == (400, 200)

    def test_画框后画面尺寸不变(self) -> None:
        payload = annotate_boxes(jpeg(640, 360), ((0.0, 0.0, 1.0, 1.0),))
        with Image.open(io.BytesIO(payload)) as image:
            assert image.size == (640, 360)

    def test_框内像素被改写(self) -> None:
        blank = jpeg(400, 200)
        drawn = annotate_boxes(blank, ((0.1, 0.1, 0.9, 0.9),))
        assert drawn != blank

    def test_无框时原样返回画面(self) -> None:
        payload = annotate_boxes(jpeg(400, 200), ())
        with Image.open(io.BytesIO(payload)) as image:
            assert image.size == (400, 200)

    def test_无效框被跳过不报错(self) -> None:
        payload = annotate_boxes(jpeg(400, 200), ((0.9, 0.9, 0.1, 0.1),))
        with Image.open(io.BytesIO(payload)) as image:
            assert image.size == (400, 200)

    def test_越界坐标被收敛(self) -> None:
        payload = annotate_boxes(jpeg(400, 200), ((-0.5, -0.5, 1.5, 1.5),))
        with Image.open(io.BytesIO(payload)) as image:
            assert image.size == (400, 200)

    def test_多个框都被画出(self) -> None:
        one = annotate_boxes(jpeg(400, 200), ((0.1, 0.1, 0.2, 0.2),))
        two = annotate_boxes(
            jpeg(400, 200), ((0.1, 0.1, 0.2, 0.2), (0.6, 0.6, 0.8, 0.8))
        )
        assert one != two


class Test默认推送整幅画面:
    def test_默认上传整幅画面(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host)
        notifier.notify(event(boxes=((0.1, 0.1, 0.3, 0.4),)))
        with Image.open(io.BytesIO(host.uploaded[0])) as image:
            assert image.size == (400, 200)

    def test_默认画出检测框(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host)
        notifier.notify(event(boxes=((0.1, 0.1, 0.3, 0.4),)))
        assert host.uploaded[0] != jpeg()

    def test_显式开启裁剪才裁剪(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host, crop=True)
        notifier.notify(event(boxes=((0.1, 0.1, 0.3, 0.4),)))
        with Image.open(io.BytesIO(host.uploaded[0])) as image:
            assert image.size != (400, 200)

    def test_无检测框时推送原画面(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host)
        notifier.notify(event(boxes=()))
        with Image.open(io.BytesIO(host.uploaded[0])) as image:
            assert image.size == (400, 200)


class Test运行状态标记:
    def _client(self, tmp_path: Path) -> object:
        from fastapi.testclient import TestClient

        from llm_ipc_monitor.adapters import FakeVideoSource
        from llm_ipc_monitor.config import MonitorConfig
        from llm_ipc_monitor.hub import FrameHub
        from llm_ipc_monitor.rules import Rule
        from llm_ipc_monitor.tasks import Task, TaskState, TaskStore
        from llm_ipc_monitor.web import Runtime, create_app

        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        runtime.store.upsert(
            Task(
                id="t1",
                rule=Rule(name="盆栽监测", kind="object", prompt="a potted plant"),
                duration_seconds=600.0,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        return TestClient(create_app(runtime))

    def test_状态包含任务名(self, tmp_path: Path) -> None:
        data = self._client(tmp_path).get("/api/status").json()  # type: ignore[attr-defined]
        assert data["task"]["name"] == "盆栽监测"

    def test_状态包含任务类型(self, tmp_path: Path) -> None:
        data = self._client(tmp_path).get("/api/status").json()  # type: ignore[attr-defined]
        assert data["task"]["kind"] == "object"

    def test_具象监测有中文标签(self, tmp_path: Path) -> None:
        data = self._client(tmp_path).get("/api/status").json()  # type: ignore[attr-defined]
        assert data["task"]["kind_label"] == "具象监测"

    def test_没有任务时任务字段为空(self, tmp_path: Path) -> None:
        from fastapi.testclient import TestClient

        from llm_ipc_monitor.adapters import FakeVideoSource
        from llm_ipc_monitor.config import MonitorConfig
        from llm_ipc_monitor.hub import FrameHub
        from llm_ipc_monitor.tasks import TaskStore
        from llm_ipc_monitor.web import Runtime, create_app

        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "empty.json"),
        )
        data = TestClient(create_app(runtime)).get("/api/status").json()
        assert data["task"] is None

    def test_页面有运行横幅与蓝框样式(self, tmp_path: Path) -> None:
        html = self._client(tmp_path).get("/").text  # type: ignore[attr-defined]
        assert 'id="taskBanner"' in html
        assert "运行中" in html
        assert "stage.running" in html
        assert "#3b82f6" in html
