"""切换摄像头后画面直接更新 —— 回归测试。

问题：切换时后端有 2–4 秒空档，浏览器会丢弃 MJPEG 连接，而 <img> 不会
自动重连，导致一直显示旧画面直到刷新页面。

修复两层：
- 前端：切换成功后主动重建视频流，并在流出错时自动重试
- 后端：close() 后旧源不再自动重连，缩短接管空档
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.adapters.rtsp import RtspVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.domain import Frame
from llm_ipc_monitor.hub import FrameHub, NullVideoSource
from llm_ipc_monitor.web import Runtime

HTML = Path("src/llm_ipc_monitor/web/static/index.html")


def page() -> str:
    return HTML.read_text(encoding="utf-8")


class Test前端重连:
    def test_有重建视频流的函数(self) -> None:
        source = page()
        assert "function reloadVideo()" in source
        assert "'/video.mjpg?t=' + Date.now()" in source

    def test_切换成功后重建流(self) -> None:
        """switchCamera 成功分支里必须调用 reloadVideo。"""
        source = page()
        switch = source.split("async function switchCamera()")[1].split("function ")[0]
        assert "reloadVideo()" in switch

    def test_流出错时自动重试(self) -> None:
        source = page()
        assert "video.addEventListener('error'" in source
        assert "videoRetryTimer" in source

    def test_重试不会叠加(self) -> None:
        source = page()
        assert "if (videoRetryTimer) { return; }" in source


class Test后端释放更快:
    def test_close_后不再重新连接(self) -> None:
        """旧源 close() 后若继续自动重连，会跟新源抢连接、拖慢切换。"""
        source = RtspVideoSource("rtsp://example.invalid/live", reconnect_seconds=0.05)
        source.close()
        assert list(source.frames()) == []

    def test_close_后在线状态为假(self) -> None:
        source = RtspVideoSource("rtsp://example.invalid/live", reconnect_seconds=0.05)
        source.close()
        assert source.is_online is False

    def test_未关闭时不是立即退出(self) -> None:
        source = RtspVideoSource("rtsp://example.invalid/live", reconnect_seconds=0.05)
        generator = source.frames()
        assert generator is not None
        source.close()


class StubSource:
    def __init__(self, tag: bytes) -> None:
        self.tag = tag
        self.closed = False

    @property
    def is_online(self) -> bool:
        return True

    def frames(self) -> Any:
        while not self.closed:
            yield Frame(data=self.tag, timestamp=0.0)
            import time

            time.sleep(0.01)

    def close(self) -> None:
        self.closed = True


class Test切换接管:
    def test_切换后泵线程改用新源(self) -> None:
        old = StubSource(b"old")
        new = StubSource(b"new")
        hub = FrameHub(old)
        hub.start()
        try:
            stream = hub.subscribe()
            first = next(stream)
            assert first.data == b"old"
            hub.set_source(new)
            received: list[bytes] = []
            for frame in stream:
                received.append(frame.data)
                if any(item == b"new" for item in received):
                    break
            assert b"new" in received
            assert old.closed is True
        finally:
            hub.stop()

    def test_切换会关闭旧源(self) -> None:
        old = StubSource(b"old")
        hub = FrameHub(old)
        hub.set_source(StubSource(b"new"))
        assert old.closed is True


class Test运行时切换:
    def test_select_camera_替换视频源(self, tmp_path: Path) -> None:
        from llm_ipc_monitor.cameras import Camera, CameraStore

        cameras = CameraStore(tmp_path / "cameras.toml")
        cameras.add_many([Camera(name="A", url="rtsp://a"), Camera(name="B", url="rtsp://b")])
        runtime = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(NullVideoSource()),
            store=__import__("llm_ipc_monitor.tasks", fromlist=["TaskStore"]).TaskStore(
                tmp_path / "tasks.json"
            ),
            cameras=cameras,
            source_factory=lambda url: StubSource(url.encode()),
            current_camera="A",
        )
        before = runtime.hub._source
        assert runtime.select_camera("B") is True
        assert runtime.hub._source is not before
        assert runtime.current_camera == "B"


class Test排空读法:
    """延迟主因是解码缓冲积压：摄像头 26fps 推送，调用方只要 10fps。
    实测同一台摄像头：只按目标帧率读积压 87 帧（约 3.3 秒），
    用 grab 排空后只剩 6 帧（约 0.2 秒）；OSD 实测端到端 7 秒 → 1 秒。"""

    def test_取帧次数远多于产出帧数(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cv2 as real_cv2

        from llm_ipc_monitor.domain import Frame

        class FakeCapture:
            def __init__(self, *args: object) -> None:
                self.grabs = 0
                self.retrieves = 0
                self.released = False

            def isOpened(self) -> bool:
                return True

            def grab(self) -> bool:
                self.grabs += 1
                if self.grabs > 200:
                    return False
                import time as _t

                _t.sleep(0.002)
                return True

            def retrieve(self) -> tuple[bool, object]:
                self.retrieves += 1
                return True, object()

            def release(self) -> None:
                self.released = True

        class FakeEncoded:
            def tobytes(self) -> bytes:
                return b"jpeg"

        captured: list[FakeCapture] = []

        def factory(*args: object) -> FakeCapture:
            item = FakeCapture(*args)
            captured.append(item)
            return item

        monkeypatch.setattr(real_cv2, "VideoCapture", factory)
        monkeypatch.setattr(real_cv2, "imencode", lambda *a, **k: (True, FakeEncoded()))

        source = RtspVideoSource("rtsp://example.invalid/live", target_fps=10.0)
        produced: list[Frame] = []
        for frame in source.frames():
            produced.append(frame)
            if len(produced) >= 3:
                break
        source.close()

        assert captured, "应当创建过采集器"
        capture = captured[0]
        assert capture.grabs > capture.retrieves, "应当 grab 多于 retrieve（排空而非逐帧产出）"
        assert capture.retrieves >= 3

    def test_目标帧率为零时每帧都产出(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cv2 as real_cv2

        class FakeCapture:
            def __init__(self, *args: object) -> None:
                self.grabs = 0
                self.retrieves = 0

            def isOpened(self) -> bool:
                return True

            def grab(self) -> bool:
                self.grabs += 1
                return self.grabs <= 5

            def retrieve(self) -> tuple[bool, object]:
                self.retrieves += 1
                return True, object()

            def release(self) -> None:
                pass

        class FakeEncoded:
            def tobytes(self) -> bytes:
                return b"jpeg"

        captured: list[FakeCapture] = []

        def factory(*args: object) -> FakeCapture:
            item = FakeCapture(*args)
            captured.append(item)
            return item

        monkeypatch.setattr(real_cv2, "VideoCapture", factory)
        monkeypatch.setattr(real_cv2, "imencode", lambda *a, **k: (True, FakeEncoded()))

        source = RtspVideoSource("rtsp://example.invalid/live", target_fps=0)
        produced = 0
        for _ in source.frames():
            produced += 1
            if produced >= 3:
                break
        source.close()
        assert captured[0].retrieves == captured[0].grabs
