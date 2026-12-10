"""监测任务的持久化。

服务重启或断电后，重启前在跑的任务**不自动恢复**，全部标记为未恢复，
由使用者在界面上看到提示后手动重开。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from llm_ipc_monitor.rules import Rule

__all__ = ["Task", "TaskState", "TaskStore"]


class TaskState(Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    UNRECOVERED = "unrecovered"


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    rule: Rule
    duration_seconds: float | None
    started_at: float
    state: TaskState


class TaskStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load_all(self) -> list[Task]:
        if not self._path.exists():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        return [_decode(item) for item in raw if isinstance(item, dict)]

    def save_all(self, tasks: Sequence[Task]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps([_encode(task) for task in tasks], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def running(self) -> list[Task]:
        return [task for task in self.load_all() if task.state is TaskState.RUNNING]

    def unrecovered(self) -> list[Task]:
        return [task for task in self.load_all() if task.state is TaskState.UNRECOVERED]

    def can_start(self) -> bool:
        """一期单任务：同一时刻只允许一个任务在跑。"""
        return not self.running()

    def mark_restart(self) -> list[Task]:
        """启动时调用：把重启前在跑的任务标记为未恢复，返回受影响的任务。"""
        tasks = self.load_all()
        affected: list[Task] = []
        updated: list[Task] = []
        for task in tasks:
            if task.state is TaskState.RUNNING:
                marked = Task(
                    id=task.id,
                    rule=task.rule,
                    duration_seconds=task.duration_seconds,
                    started_at=task.started_at,
                    state=TaskState.UNRECOVERED,
                )
                affected.append(marked)
                updated.append(marked)
            else:
                updated.append(task)
        self.save_all(updated)
        return affected

    def upsert(self, task: Task) -> None:
        tasks = self.load_all()
        replaced = False
        for index, existing in enumerate(tasks):
            if existing.id == task.id:
                tasks[index] = task
                replaced = True
                break
        if not replaced:
            tasks.append(task)
        self.save_all(tasks)


def _encode(task: Task) -> dict[str, object]:
    return {
        "id": task.id,
        "rule": task.rule.model_dump(),
        "duration_seconds": task.duration_seconds,
        "started_at": task.started_at,
        "state": task.state.value,
    }


def _decode(item: dict[str, object]) -> Task:
    duration = item.get("duration_seconds")
    return Task(
        id=str(item["id"]),
        rule=Rule.model_validate(item["rule"]),
        duration_seconds=float(duration) if isinstance(duration, int | float) else None,
        started_at=float(item["started_at"]),  # type: ignore[arg-type]
        state=TaskState(str(item["state"])),
    )
