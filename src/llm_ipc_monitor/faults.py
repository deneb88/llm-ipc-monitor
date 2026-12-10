"""故障分级：故障与监测事件是两种独立类型的通知，同一故障不重复刷屏。"""

from __future__ import annotations

from enum import Enum

from llm_ipc_monitor.adapters import Notifier
from llm_ipc_monitor.domain import Alert, AlertCategory

__all__ = ["FaultKind", "FaultReporter"]


class FaultKind(Enum):
    VIDEO_OFFLINE = "video_offline"
    FRAME_EXTRACTION = "frame_extraction"
    MODEL_UNAVAILABLE = "model_unavailable"
    NOTIFY_FAILED = "notify_failed"


class FaultReporter:
    def __init__(self, notifier: Notifier, repeat_seconds: float = 1800.0) -> None:
        self._notifier = notifier
        self._repeat = repeat_seconds
        self._last_reported: dict[FaultKind, float] = {}

    def report(self, kind: FaultKind, message: str, now: float) -> bool:
        last = self._last_reported.get(kind)
        if last is not None and now - last < self._repeat:
            return False
        self._last_reported[kind] = now
        self._notifier.notify_alert(
            Alert(
                category=AlertCategory.FAULT,
                title=f"监测故障：{kind.value}",
                body=message,
            )
        )
        return True

    def clear(self, kind: FaultKind) -> None:
        self._last_reported.pop(kind, None)
