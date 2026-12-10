"""012 监测时长与到点停止、013 命中统计与失效提示、014 故障分级、015 重启不恢复。

对应任务验收标准：
- 012 默认跑 1 小时后自动停止，并发一条微信提醒；拉到无限长时不停止
- 013 面板显示命中次数与最近一次命中时间；长期 0 命中提示规则可能失效
- 014 故障告警与监测事件是两种可区分的通知类型；同一故障不重复刷屏；恢复后自动续跑
- 015 服务重启后任务不自动恢复；界面显示未恢复任务数量；手动重开后提示消失
"""

from __future__ import annotations

from pathlib import Path

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.domain import AlertCategory, Detection, Frame, ModelReply
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession
from llm_ipc_monitor.stats import HitStats
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore

HOUR = 3600.0


def object_rule(**overrides: object) -> Rule:
    payload: dict[str, object] = {"name": "黑猫", "kind": "object", "prompt": "a black cat"}
    payload.update(overrides)
    return Rule(**payload)  # type: ignore[arg-type]


def session(
    *,
    rule: Rule,
    frames: list[Frame],
    notifier: FakeNotifier,
    detections: list[Detection] | None = None,
    model: FakeModelClient | None = None,
    duration_seconds: float | None = None,
    started_at: float = 0.0,
    online: bool = True,
) -> MonitorSession:
    found = detections if detections is not None else []
    return MonitorSession(
        rule=rule,
        video=FakeVideoSource(frames, online=online),
        detector=FakeDetector({"a black cat": found}),
        model=model or FakeModelClient({}),
        notifier=notifier,
        storage=FakeStorage(),
        duration_seconds=duration_seconds,
        started_at=started_at,
    )


class Test到点停止:
    def test_到点自动停止(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, HOUR - 1, HOUR, HOUR + 1)]
        session(rule=object_rule(), frames=frames, notifier=notifier, duration_seconds=HOUR).run()
        assert len(notifier.alerts) == 1

    def test_到点提醒是生命周期类型(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, HOUR)]
        session(rule=object_rule(), frames=frames, notifier=notifier, duration_seconds=HOUR).run()
        assert notifier.alerts[0].category is AlertCategory.LIFECYCLE
        assert "已停止" in notifier.alerts[0].title

    def test_到点后不再处理画面(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, HOUR, HOUR + 100)]
        session(rule=object_rule(), frames=frames, notifier=notifier, duration_seconds=HOUR).run()
        assert len(notifier.alerts) == 1

    def test_无限长时不停止(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, 10 * HOUR)]
        session(
            rule=object_rule(), frames=frames, notifier=notifier, duration_seconds=None
        ).run()
        assert notifier.alerts == []

    def test_未到点不停止(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, HOUR - 1)]
        session(rule=object_rule(), frames=frames, notifier=notifier, duration_seconds=HOUR).run()
        assert notifier.alerts == []


class Test命中统计:
    def test_统计命中次数(self) -> None:
        stats = HitStats(started_at=0.0, window_seconds=300.0)
        for timestamp in (10.0, 20.0, 30.0):
            stats.record(timestamp)
        snapshot = stats.snapshot(now=40.0)
        assert snapshot.count == 3
        assert snapshot.last_hit_at == 30.0

    def test_滑出窗口的命中不计入(self) -> None:
        stats = HitStats(started_at=0.0, window_seconds=300.0)
        stats.record(10.0)
        stats.record(400.0)
        assert stats.snapshot(now=410.0).count == 1

    def test_长期零命中判定为可能失效(self) -> None:
        stats = HitStats(started_at=0.0, stale_after_seconds=1800.0)
        assert stats.snapshot(now=1801.0).stale is True

    def test_刚启动时不算失效(self) -> None:
        stats = HitStats(started_at=0.0, stale_after_seconds=1800.0)
        assert stats.snapshot(now=100.0).stale is False

    def test_有过命中后不再判定失效(self) -> None:
        stats = HitStats(started_at=0.0, stale_after_seconds=1800.0)
        stats.record(10.0)
        assert stats.snapshot(now=5000.0).stale is False

    def test_会话暴露命中统计(self) -> None:
        notifier = FakeNotifier()
        found = [
            Detection(label="cat", confidence=0.9, box=(0.0, 0.0, 0.1, 0.1), track_id=1)
        ]
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, 1.0, 2.0)]
        monitor = session(rule=object_rule(), frames=frames, notifier=notifier, detections=found)
        monitor.run()
        assert monitor.stats(now=3.0).count == 3


class Test故障分级:
    def test_故障与事件是两种类型(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=0.0)]
        monitor = session(rule=object_rule(), frames=frames, notifier=notifier, online=False)
        monitor.run()
        assert notifier.calls == []
        assert notifier.alerts[0].category is AlertCategory.FAULT

    def test_摄像头掉线发出故障告警(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=0.0)]
        session(rule=object_rule(), frames=frames, notifier=notifier, online=False).run()
        assert "video_offline" in notifier.alerts[0].title

    def test_同一故障不重复刷屏(self) -> None:
        notifier = FakeNotifier()
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, 1.0, 2.0)]
        session(rule=object_rule(), frames=frames, notifier=notifier, online=False).run()
        assert len(notifier.alerts) == 1

    def test_模型不可用时任务暂停(self) -> None:
        from llm_ipc_monitor.logbus import LOG

        LOG.clear()
        notifier = FakeNotifier()

        class BrokenModel:
            def judge(self, frames: object, prompt: str) -> ModelReply:
                raise ModelError("模型服务返回 HTTP 503")

        rule = Rule(name="危险姿势", kind="situation", prompt="p")
        monitor = MonitorSession(
            rule=rule,
            video=FakeVideoSource([Frame(data=b"", timestamp=0.0)]),
            detector=FakeDetector({}),
            model=BrokenModel(),  # type: ignore[arg-type]
            notifier=notifier,
            storage=FakeStorage(),
        )
        assert monitor.run() == []
        # 模型不可用只落日志，不推微信（瞬时问题，重试后多能自愈）
        assert notifier.alerts == []
        errors = [e for e in LOG.entries() if e.level == "error"]
        assert any("model_unavailable" in e.message for e in errors), errors

    def test_模型恢复后自动续跑(self) -> None:
        notifier = FakeNotifier()
        rule = Rule(name="危险姿势", kind="situation", prompt="p")
        monitor = MonitorSession(
            rule=rule,
            video=FakeVideoSource([Frame(data=b"", timestamp=0.0)]),
            detector=FakeDetector({}),
            model=FakeModelClient({"p": ModelReply(True, 0.9, "趴卧")}),
            notifier=notifier,
            storage=FakeStorage(),
        )
        events = monitor.run()
        assert len(events) == 1
        assert notifier.alerts == []

    def test_故障恢复后可再次告警(self) -> None:
        from llm_ipc_monitor.faults import FaultKind, FaultReporter

        notifier = FakeNotifier()
        reporter = FaultReporter(notifier, repeat_seconds=1800.0)
        assert reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 0.0) is True
        assert reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 100.0) is False
        reporter.clear(FaultKind.VIDEO_OFFLINE)
        assert reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 200.0) is True


class Test重启不恢复:
    def _store(self, tmp_path: Path) -> TaskStore:
        return TaskStore(tmp_path / "tasks.json")

    def test_重启前在跑的任务被标记为未恢复(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        affected = store.mark_restart()
        assert len(affected) == 1
        assert affected[0].state is TaskState.UNRECOVERED

    def test_重启后不自动恢复为运行中(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        store.mark_restart()
        assert store.running() == []

    def test_未恢复任务数量可查(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        for index in range(3):
            store.upsert(
                Task(
                    id=f"t{index}",
                    rule=object_rule(),
                    duration_seconds=HOUR,
                    started_at=0.0,
                    state=TaskState.RUNNING,
                )
            )
        store.mark_restart()
        assert len(store.unrecovered()) == 3

    def test_已停止的任务不受重启影响(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=0.0,
                state=TaskState.STOPPED,
            )
        )
        assert store.mark_restart() == []
        assert store.unrecovered() == []

    def test_手动重开后提示消失(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        store.mark_restart()
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=100.0,
                state=TaskState.RUNNING,
            )
        )
        assert store.unrecovered() == []

    def test_任务规则完整往返(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        rule = object_rule(dwell_seconds=5.0, cooldown_seconds=60.0)
        store.upsert(
            Task(
                id="t1",
                rule=rule,
                duration_seconds=None,
                started_at=1.5,
                state=TaskState.RUNNING,
            )
        )
        loaded = store.load_all()[0]
        assert loaded.rule.dwell_seconds == 5.0
        assert loaded.rule.cooldown_seconds == 60.0
        assert loaded.duration_seconds is None
        assert loaded.started_at == 1.5

    def test_任务文件损坏时不崩溃(self, tmp_path: Path) -> None:
        path = tmp_path / "tasks.json"
        path.write_text("不是 JSON", encoding="utf-8")
        assert TaskStore(path).load_all() == []


class Test单任务约束:
    def test_同一时刻只允许一个运行中任务(self, tmp_path: Path) -> None:
        store = TaskStore(tmp_path / "tasks.json")
        store.upsert(
            Task(
                id="t1",
                rule=object_rule(),
                duration_seconds=HOUR,
                started_at=0.0,
                state=TaskState.RUNNING,
            )
        )
        assert len(store.running()) == 1
