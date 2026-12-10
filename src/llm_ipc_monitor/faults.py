"""故障分级：按配置决定哪些故障推微信，其余只落日志。

模型不可用、抽帧失败这类多为瞬时问题，重试后大多自愈，
每次都推微信只会造成噪音。摄像头离线意味着监测已经失效，
仍然值得打扰。
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum

from llm_ipc_monitor.adapters import Notifier
from llm_ipc_monitor.domain import Alert, AlertCategory
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.notify_text import NotifyTemplates

__all__ = ["DEFAULT_NOTIFY_KINDS", "FaultKind", "FaultReporter"]

DEFAULT_NOTIFY_KINDS = ("video_offline",)


class FaultKind(Enum):
    VIDEO_OFFLINE = "video_offline"
    FRAME_EXTRACTION = "frame_extraction"
    MODEL_UNAVAILABLE = "model_unavailable"
    NOTIFY_FAILED = "notify_failed"


class FaultReporter:
    def __init__(
        self,
        notifier: Notifier,
        repeat_seconds: float = 1800.0,
        notify_kinds: Sequence[str] | None = None,
        templates: NotifyTemplates | None = None,
    ) -> None:
        self._notifier = notifier
        self._repeat = repeat_seconds
        self._notify_kinds = set(
            DEFAULT_NOTIFY_KINDS if notify_kinds is None else notify_kinds
        )
        self._templates = templates or NotifyTemplates()
        self._last_reported: dict[FaultKind, float] = {}

    def report(self, kind: FaultKind, message: str, now: float) -> bool:
        """记录故障；返回是否发出了微信通知（去重期内或非通知类返回 False）。"""
        last = self._last_reported.get(kind)
        if last is not None and now - last < self._repeat:
            LOG.emit(
                "fault",
                f"{kind.value} 仍在持续（{self._repeat:.0f} 秒内不重复告警）：{message}",
                level="warn",
            )
            return False

        self._last_reported[kind] = now
        LOG.emit("fault", f"{kind.value}：{message}", level="error")

        if kind.value not in self._notify_kinds:
            return False

        try:
            self._notifier.notify_alert(
                Alert(
                    category=AlertCategory.FAULT,
                    title=self._templates.render_fault_title(kind.value),
                    body=message,
                )
            )
        except Exception as exc:  # noqa: BLE001
            # 告警发不出去不能让调用方崩掉——尤其摄像头离线时，正好是这个路径。
            LOG.emit("fault", f"故障告警发送失败：{exc}", level="error")
            return False
        return True

    def clear(self, kind: FaultKind) -> None:
        self._last_reported.pop(kind, None)
