"""命中统计：面板显示规则最近命中了多少次，以及规则是否可能失效。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

__all__ = ["HitSnapshot", "HitStats"]


@dataclass(frozen=True, slots=True)
class HitSnapshot:
    count: int
    last_hit_at: float | None
    window_seconds: float
    stale: bool


class HitStats:
    """滑动窗口命中统计。

    这是"规则直接启用、不试跑"这个决策的唯一兜底：它能发现规则完全不命中，
    但发现不了"命中但判错"。
    """

    def __init__(
        self,
        started_at: float,
        window_seconds: float = 300.0,
        stale_after_seconds: float = 1800.0,
    ) -> None:
        self._started_at = started_at
        self._window = window_seconds
        self._stale_after = stale_after_seconds
        self._hits: deque[float] = deque()
        self._last_hit_at: float | None = None

    def record(self, timestamp: float) -> None:
        self._hits.append(timestamp)
        self._last_hit_at = timestamp

    def snapshot(self, now: float) -> HitSnapshot:
        while self._hits and now - self._hits[0] > self._window:
            self._hits.popleft()
        stale = self._last_hit_at is None and now - self._started_at >= self._stale_after
        return HitSnapshot(
            count=len(self._hits),
            last_hit_at=self._last_hit_at,
            window_seconds=self._window,
            stale=stale,
        )
