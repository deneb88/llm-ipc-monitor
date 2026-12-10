"""日志总线：把系统内部过程汇聚成一条可供界面展示的流。

用模块级单例，各适配器直接 ``LOG.emit(...)``，避免把日志对象层层透传。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

__all__ = ["LOG", "LogBus", "LogEntry"]

DEFAULT_CAPACITY = 500


@dataclass(frozen=True, slots=True)
class LogEntry:
    seq: int
    timestamp: float
    level: str
    source: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


class LogBus:
    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._seq = 0
        self._lock = threading.Lock()

    def emit(
        self,
        source: str,
        message: str,
        level: str = "info",
        **data: Any,
    ) -> LogEntry:
        with self._lock:
            self._seq += 1
            entry = LogEntry(
                seq=self._seq,
                timestamp=time.time(),
                level=level,
                source=source,
                message=message,
                data=data,
            )
            self._entries.append(entry)
            return entry

    def entries(self, since: int = 0) -> list[LogEntry]:
        with self._lock:
            return [entry for entry in self._entries if entry.seq > since]

    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


LOG = LogBus()
