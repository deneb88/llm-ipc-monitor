"""事件生成：把判定序列变成事件。

三条时间规则：
- 边沿触发：目标从"无"到"有"的那一刻产生一次事件
- 目标重现：消失超过 ``reappear_seconds`` 后再次出现才算新事件
- 冷却：同一目标在 ``cooldown_seconds`` 内不重复产生事件

只依赖判定与帧，不依赖模型、摄像头或通知渠道。
"""

from __future__ import annotations

from llm_ipc_monitor.domain import Event, Frame, Verdict

__all__ = ["EventGenerator"]


class EventGenerator:
    def __init__(
        self,
        rule_name: str,
        cooldown_seconds: float = 300.0,
        reappear_seconds: float = 10.0,
    ) -> None:
        self._rule_name = rule_name
        self._cooldown = cooldown_seconds
        self._reappear = reappear_seconds
        self._last_seen: dict[str, float] = {}
        self._last_event: dict[str, float] = {}

    def consider(self, verdict: Verdict, frame: Frame) -> Event | None:
        if not verdict.matched or verdict.target_id is None:
            return None

        target = verdict.target_id
        now = frame.timestamp

        last_seen = self._last_seen.get(target)
        self._last_seen[target] = now
        if last_seen is not None and now - last_seen <= self._reappear:
            return None

        last_event = self._last_event.get(target)
        if last_event is not None and now - last_event < self._cooldown:
            return None

        self._last_event[target] = now
        return Event(
            rule_name=self._rule_name,
            timestamp=now,
            confidence=verdict.confidence,
            description=verdict.description,
            target_id=target,
            frame=frame,
            box=verdict.box,
            boxes=verdict.boxes,
        )
