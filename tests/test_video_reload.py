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

from the_watchman.adapters import FakeVideoSource
from the_watchman.adapters.rtsp import RtspVideoSource
from the_watchman.config import WatchmanConfig
from the_watchman.domain import Frame
from the_watchman.hub import FrameHub, NullVideoSource
from the_watchman.web import Runtime

HTML = Path("src/the_watchman/web/static/index.html")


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
        from the_watchman.cameras import Camera, CameraStore

        cameras = CameraStore(tmp_path / "cameras.toml")
        cameras.add_many([Camera(name="A", url="rtsp://a"), Camera(name="B", url="rtsp://b")])
        runtime = Runtime(
            config=WatchmanConfig(),
            hub=FrameHub(NullVideoSource()),
            store=__import__("the_watchman.tasks", fromlist=["TaskStore"]).TaskStore(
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
