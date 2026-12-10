"""领域数据：帧、检测结果、模型回复、判定、事件、告警。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = [
    "Alert",
    "AlertCategory",
    "Box",
    "Detection",
    "Event",
    "Frame",
    "ModelReply",
    "Verdict",
]

Box = tuple[float, float, float, float]


class AlertCategory(Enum):
    """非监测事件的通知类型，与监测事件本身区分开。"""

    FAULT = "fault"
    LIFECYCLE = "lifecycle"


@dataclass(frozen=True, slots=True)
class Frame:
    data: bytes
    timestamp: float


@dataclass(frozen=True, slots=True)
class Detection:
    label: str
    confidence: float
    box: Box
    track_id: int


@dataclass(frozen=True, slots=True)
class ModelReply:
    matched: bool
    confidence: float
    description: str


@dataclass(frozen=True, slots=True)
class Verdict:
    matched: bool
    confidence: float
    description: str
    target_id: str | None
    box: Box | None = None
    boxes: tuple[Box, ...] = ()


@dataclass(frozen=True, slots=True)
class Event:
    rule_name: str
    timestamp: float
    confidence: float
    description: str
    target_id: str | None
    frame: Frame | None
    box: Box | None = None
    boxes: tuple[Box, ...] = ()


@dataclass(frozen=True, slots=True)
class Alert:
    category: AlertCategory
    title: str
    body: str
