"""事件落盘与保留期清理。"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from uuid import uuid4

from the_watchman.domain import Event

__all__ = ["FileStorage"]

DAY_SECONDS = 86400.0
_UNSAFE = re.compile(r"[^\w-]+")


def _slug(text: str) -> str:
    return _UNSAFE.sub("-", text).strip("-") or "event"


def _parse_timestamp(name: str) -> float | None:
    head = name.split("-", 1)[0]
    try:
        return float(head)
    except ValueError:
        return None


class FileStorage:
    def __init__(self, root: Path, retention_days: int) -> None:
        self._events = root / "events"
        self._retention_seconds = retention_days * DAY_SECONDS

    def save(self, event: Event) -> Path:
        directory = (
            self._events
            / f"{event.timestamp:020.6f}-{_slug(event.rule_name)}-{uuid4().hex[:8]}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "rule_name": event.rule_name,
            "timestamp": event.timestamp,
            "confidence": event.confidence,
            "description": event.description,
            "target_id": event.target_id,
        }
        (directory / "event.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if event.frame is not None:
            (directory / "frame.bin").write_bytes(event.frame.data)
        return directory

    def cleanup(self, now: float) -> int:
        if not self._events.exists():
            return 0
        cutoff = now - self._retention_seconds
        removed = 0
        for directory in self._events.iterdir():
            if not directory.is_dir():
                continue
            timestamp = _parse_timestamp(directory.name)
            if timestamp is None or timestamp >= cutoff:
                continue
            shutil.rmtree(directory)
            removed += 1
        return removed
