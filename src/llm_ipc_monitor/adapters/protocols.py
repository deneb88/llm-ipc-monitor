"""适配器接口：判定与事件逻辑只依赖这些协议，不依赖任何具体实现。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Protocol

from llm_ipc_monitor.domain import Alert, Detection, Event, Frame, ModelReply

__all__ = [
    "Detector",
    "ModelClient",
    "Notifier",
    "Storage",
    "TextModelClient",
    "VideoSource",
]


class VideoSource(Protocol):
    @property
    def is_online(self) -> bool: ...

    def frames(self) -> Iterator[Frame]: ...


class Detector(Protocol):
    def detect(self, frame: Frame, query: str) -> Sequence[Detection]: ...


class ModelClient(Protocol):
    def judge(self, frames: Sequence[Frame], prompt: str) -> ModelReply: ...


class TextModelClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class Notifier(Protocol):
    def notify(self, event: Event, image_url: str | None = None) -> None: ...

    def notify_alert(self, alert: Alert) -> None: ...


class Storage(Protocol):
    def save(self, event: Event) -> Path: ...
