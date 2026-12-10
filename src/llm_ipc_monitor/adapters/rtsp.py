"""RTSP 视频源：真实摄像头适配器。

两个稳定性要点：
- 强制 TCP 传输：UDP 丢包会让 HEVC 解码器丢失参考帧，表现为周期性离线
- 连续失败才判定离线：单次读帧失败是瞬时抖动，不该放大成一次重连
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator

import cv2

from llm_ipc_monitor.domain import Frame
from llm_ipc_monitor.logbus import LOG

__all__ = ["RtspVideoSource"]

JPEG_QUALITY = 80
TRANSPORT_OPTION = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
TCP_TRANSPORT = "rtsp_transport;tcp"


class RtspVideoSource:
    def __init__(
        self,
        url: str,
        target_fps: float = 10.0,
        reconnect_seconds: float = 2.0,
        max_consecutive_failures: int = 5,
    ) -> None:
        self._url = url
        self._interval = 1.0 / target_fps if target_fps > 0 else 0.0
        self._reconnect = reconnect_seconds
        self._threshold = max_consecutive_failures
        self._capture: cv2.VideoCapture | None = None
        self._online = False
        self._failures = 0
        self._frames_read = 0
        self._closed = False
        self._last_emit = 0.0
        os.environ.setdefault(TRANSPORT_OPTION, TCP_TRANSPORT)
        LOG.emit("video", "视频源已创建（强制 TCP 传输）", url_host=_host_of(url))

    @property
    def is_online(self) -> bool:
        return self._online

    def frames(self) -> Iterator[Frame]:
        """按目标帧率产出帧，同时把解码缓冲区读空。

        摄像头以 26fps 左右推送，而调用方通常只要 10fps。如果只按目标帧率读，
        多出来的帧会堆在 FFmpeg 的解码缓冲里，越积越多——实测能积压 87 帧
        （约 3.3 秒）。所以这里用 grab() 按源速率把缓冲排空（grab 只解复用，
        成本实测约 3% 单核），只在到点时才 retrieve() 并产出。
        """
        while not self._closed:
            if self._capture is None:
                self._capture = cv2.VideoCapture(self._url)
                if not self._capture.isOpened():
                    self._release()

            if self._capture is not None and self._capture.grab():
                self._failures = 0
                if not self._online:
                    LOG.emit("video", "摄像头恢复在线", level="info", frames=self._frames_read)
                    self._online = True

                due = self._interval <= 0 or (
                    time.monotonic() - self._last_emit
                ) >= self._interval
                if not due:
                    continue

                ok, image = self._capture.retrieve()
                if not ok or image is None:
                    continue
                success, encoded = cv2.imencode(
                    ".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY]
                )
                if not success:
                    continue
                self._last_emit = time.monotonic()
                self._frames_read += 1
                yield Frame(data=encoded.tobytes(), timestamp=time.time())
                continue

            self._failures += 1
            if self._failures < self._threshold:
                time.sleep(0.05)
                continue
            if self._online:
                LOG.emit(
                    "video",
                    f"摄像头离线：连续 {self._failures} 次读帧失败，准备重连",
                    level="warn",
                    failures=self._failures,
                )
            self._online = False
            self._release()
            time.sleep(self._reconnect)

    def close(self) -> None:
        """停止取帧。置位后 frames() 会退出，不再自动重连——
        否则切换摄像头时旧源会一直抢着连回去，拖慢新源的接管。"""
        self._closed = True
        self._release()

    def _release(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None


def _host_of(url: str) -> str:
    """日志里只留主机，不留凭据。"""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    return parsed.hostname or "unknown"
