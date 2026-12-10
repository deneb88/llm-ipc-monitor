"""通知文案模板。

文案是使用者可见的、且随语言与措辞偏好而变，所以不写死在适配器里。
模板用 ``str.format`` 的命名占位符；花括号在模板里要写成 ``{{`` ``}}``。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from llm_ipc_monitor.domain import Event

__all__ = ["NotifyTemplates", "format_time", "one_line"]


def format_time(timestamp: float) -> str:
    """通知里给人看的时间，不用裸时间戳。"""
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return str(timestamp)


@dataclass(frozen=True, slots=True)
class NotifyTemplates:
    event_title: str = "监测触发：{rule_name}"
    event_body: str = (
        "- 时间：{time}\n"
        "- 任务：{rule_name}\n"
        "- 置信度：{confidence}\n"
        "- 描述：{description}\n"
    )
    image_label: str = "画面"
    fault_title: str = "监测故障：{kind}"
    stop_title: str = "监测已停止：{rule_name}"
    stop_body: str = (
        "监测时长 {duration} 秒已用尽，任务已自动停止。需要继续请回 Web 把时长拉长。"
    )

    def render_event_title(self, event: Event) -> str:
        return one_line(self.event_title.format(rule_name=event.rule_name))

    def render_event_body(self, event: Event) -> str:
        return self.event_body.format(
            time=format_time(event.timestamp),
            timestamp=event.timestamp,
            rule_name=event.rule_name,
            confidence=f"{event.confidence:.2f}",
            description=event.description,
        )

    def render_fault_title(self, kind: str) -> str:
        return one_line(self.fault_title.format(kind=kind))

    def render_stop_title(self, rule_name: str) -> str:
        return one_line(self.stop_title.format(rule_name=rule_name))

    def render_stop_body(self, duration: float | None) -> str:
        return self.stop_body.format(duration=duration)


def one_line(text: str) -> str:
    """Server酱 的 title 不允许换行。"""
    return text.replace("\n", " ").replace("\r", " ")
