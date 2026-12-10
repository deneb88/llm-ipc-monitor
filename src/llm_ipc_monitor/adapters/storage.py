"""事件落盘与保留期清理。"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from uuid import uuid4

from llm_ipc_monitor.domain import Event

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

    def list_events(self, limit: int = 50) -> list[dict[str, object]]:
        """按时间倒序列出最近的事件记录。"""
        if not self._events.exists():
            return []
        entries: list[tuple[float, dict[str, object]]] = []
        for directory in self._events.iterdir():
            if not directory.is_dir():
                continue
            directory_ts = _parse_timestamp(directory.name)
            if directory_ts is None:
                continue
            try:
                payload = json.loads(
                    (directory / "event.json").read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                continue
            record_ts = payload.get("timestamp")
            timestamp = float(record_ts) if isinstance(record_ts, int | float) else directory_ts
            entries.append(
                (
                    timestamp,
                    {
                        "id": directory.name,
                        "timestamp": timestamp,
                        "rule_name": payload.get("rule_name", ""),
                        "confidence": payload.get("confidence", 0.0),
                        "description": payload.get("description", ""),
                        "has_thumb": (directory / "frame.bin").exists(),
                    },
                )
            )
        entries.sort(key=lambda item: item[0], reverse=True)
        return [record for _, record in entries[:limit]]

    def frame_file(self, event_id: str) -> Path | None:
        """取某条事件的截图文件。event_id 来自 URL，必须防路径穿越。"""
        if not event_id or "/" in event_id or "\\" in event_id or ".." in event_id:
            return None
        root = self._events.resolve()
        directory = (self._events / event_id).resolve()
        if not directory.is_relative_to(root) or not directory.is_dir():
            return None
        path = directory / "frame.bin"
        return path if path.is_file() else None
