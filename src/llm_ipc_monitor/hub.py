"""帧分发：后台线程读视频源，分发给实时画面推流与监测会话。

支持运行中切换视频源：订阅者保持连接，只有泵线程换一条流。
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Iterator

from llm_ipc_monitor.adapters import VideoSource
from llm_ipc_monitor.domain import Frame
from llm_ipc_monitor.logbus import LOG

__all__ = ["FrameHub", "NullVideoSource"]


class NullVideoSource:
    """没有选中摄像头时的占位源：永远离线，不产出帧。"""

    @property
    def is_online(self) -> bool:
        return False

    def frames(self) -> Iterator[Frame]:
        return iter(())


class FrameHub:
    def __init__(self, source: VideoSource, queue_size: int = 2) -> None:
        self._source = source
        self._queue_size = queue_size
        self._subscribers: list[queue.Queue[Frame]] = []
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._switch = threading.Event()
        self._latest: Frame | None = None

    @property
    def is_online(self) -> bool:
        return self._source.is_online

    @property
    def latest(self) -> Frame | None:
        return self._latest

    def set_source(self, source: VideoSource) -> None:
        """切换视频源。订阅者不受影响，泵线程会改读新源。"""
        old = self._source
        self._source = source
        self._switch.set()
        self._latest = None
        close = getattr(old, "close", None)
        if callable(close):
            close()
        LOG.emit("video", "视频源已切换")

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._pump, name="frame-hub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=5.0)

    def subscribe(self, stop: threading.Event | None = None) -> Iterator[Frame]:
        """订阅帧流。调用时立即登记，不会因为启动顺序丢帧。

        ``stop`` 用于让订阅方主动结束：传进来的事件置位后，生成器会退出
        并在 finally 里把自己从订阅者列表移除。浏览器断开 MJPEG 连接时
        必须这么做，否则死订阅者会一直挂着收帧。
        """
        channel: queue.Queue[Frame] = queue.Queue(maxsize=self._queue_size)
        with self._lock:
            self._subscribers.append(channel)
        return self._consume(channel, stop)

    def frames(self) -> Iterator[Frame]:
        """让 FrameHub 本身满足 VideoSource 协议。"""
        return self.subscribe()

    def _consume(
        self, channel: queue.Queue[Frame], stop: threading.Event | None = None
    ) -> Iterator[Frame]:
        try:
            while not self._stop.is_set():
                if stop is not None and stop.is_set():
                    return
                try:
                    yield channel.get(timeout=0.5)
                except queue.Empty:
                    continue
        finally:
            with self._lock:
                if channel in self._subscribers:
                    self._subscribers.remove(channel)

    def _pump(self) -> None:
        while not self._stop.is_set():
            self._switch.clear()
            source = self._source
            try:
                for frame in source.frames():
                    if self._stop.is_set() or self._switch.is_set():
                        break
                    self._latest = frame
                    self._distribute(frame)
            except Exception as exc:  # noqa: BLE001
                # 视频源抛异常不能让分泵线程退出——否则画面和监测会永久停摆。
                LOG.emit("video", f"视频源异常，稍后重试：{exc}", level="error")
            if self._stop.is_set():
                return
            if not self._switch.is_set():
                self._stop.wait(0.2)

    def _distribute(self, frame: Frame) -> None:
        with self._lock:
            targets = list(self._subscribers)
        for channel in targets:
            if channel.full():
                try:
                    channel.get_nowait()
                except queue.Empty:
                    pass
            channel.put_nowait(frame)
