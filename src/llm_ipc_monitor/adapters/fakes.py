"""假实现：让整条链路脱离摄像头、模型、微信、磁盘即可测试。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

from llm_ipc_monitor.domain import Alert, Detection, Event, Frame, ModelReply

__all__ = [
    "FakeDetector",
    "FakeModelClient",
    "FakeNotifier",
    "FakeStorage",
    "FakeVideoSource",
]


class FakeVideoSource:
    def __init__(self, frames: Sequence[Frame], online: bool = True) -> None:
        self._frames = list(frames)
        self._online = online

    @property
    def is_online(self) -> bool:
        return self._online

    def frames(self) -> Iterator[Frame]:
        return iter(self._frames)


class FakeDetector:
    def __init__(self, results: dict[str, Sequence[Detection]]) -> None:
        self._results = results

    def detect(self, frame: Frame, query: str) -> Sequence[Detection]:
        return self._results.get(query, [])


class FakeModelClient:
    def __init__(self, replies: dict[str, ModelReply]) -> None:
        self._replies = replies

    def judge(self, frames: Sequence[Frame], prompt: str) -> ModelReply:
        if prompt not in self._replies:
            raise KeyError(f"FakeModelClient 未配置提示词：{prompt}")
        return self._replies[prompt]


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[Event] = []
        self.image_urls: list[str | None] = []
        self.alerts: list[Alert] = []

    def notify(self, event: Event, image_url: str | None = None) -> None:
        self.calls.append(event)
        self.image_urls.append(image_url)

    def notify_alert(self, alert: Alert) -> None:
        self.alerts.append(alert)


class FakeStorage:
    def __init__(self) -> None:
        self.saved: list[Event] = []

    def save(self, event: Event) -> Path:
        self.saved.append(event)
        return Path("fake") / f"{event.rule_name}-{event.timestamp}"
