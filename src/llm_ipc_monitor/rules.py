"""规则：把"要监测什么"变成可判定的结构。

一期规则维度只有四个：全画面（无区域）、停留时长、置信度、冷却。
不支持区域划定与时段 —— schema 层面直接拒绝这两个字段。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from llm_ipc_monitor.domain import Detection, ModelReply, Verdict

__all__ = ["DwellFilter", "Rule", "evaluate_object", "evaluate_situation"]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: Literal["object", "situation"]
    prompt: str
    box_query: str = ""
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    dwell_seconds: float = Field(default=0.0, ge=0.0)
    cooldown_seconds: float = Field(default=300.0, gt=0)


def evaluate_object(rule: Rule, detections: Sequence[Detection]) -> Verdict:
    """纯函数：单帧判定，不含停留时长与任何时间状态。"""
    best = max(detections, key=lambda item: item.confidence, default=None)
    if best is None:
        return Verdict(matched=False, confidence=0.0, description="未检测到目标", target_id=None)
    return Verdict(
        matched=best.confidence >= rule.min_confidence,
        confidence=best.confidence,
        description=best.label,
        target_id=f"{best.label}#{best.track_id}",
        box=best.box,
        boxes=tuple(item.box for item in detections),
    )


def evaluate_situation(rule: Rule, reply: ModelReply) -> Verdict:
    """纯函数：置信度原样透传，规则层不做加权合成。"""
    return Verdict(
        matched=reply.matched and reply.confidence >= rule.min_confidence,
        confidence=reply.confidence,
        description=reply.description,
        target_id=rule.name,
    )


class DwellFilter:
    """停留时长：目标需要连续存在满 N 秒才算命中。"""

    def __init__(self, dwell_seconds: float) -> None:
        self._dwell = dwell_seconds
        self._first_seen: dict[str, float] = {}

    def apply(self, verdict: Verdict, timestamp: float) -> Verdict:
        if not verdict.matched or verdict.target_id is None:
            if verdict.target_id is None:
                self._first_seen.clear()
            else:
                self._first_seen.pop(verdict.target_id, None)
            return verdict

        target = verdict.target_id
        first = self._first_seen.setdefault(target, timestamp)
        if timestamp - first < self._dwell:
            return replace(verdict, matched=False)
        return verdict
