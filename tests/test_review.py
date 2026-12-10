"""二次复核：两个模型都认为成立才触发事件。

目的：压低误报。第一个模型判定成立后，再让第二个模型独立判一次；
两次都成立才落盘并通知。

关键约束：
- 只在事件候选成立时复核（边沿触发 + 冷却已把频率压低），不每帧都调
- 复核否决会消耗掉这次冷却窗口，否则目标一直在场会把复核模型打成刷屏
- 复核模型故障默认按"否决"处理（review_on_failure=reject），
  并在日志里以 error 记录，避免静默放行
"""

from __future__ import annotations

from typing import Any

import pytest

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.domain import Detection, Frame, ModelReply
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession


def detection() -> list[Detection]:
    return [Detection(label="cat", confidence=0.9, box=(0.1, 0.1, 0.3, 0.3), track_id=1)]


class ScriptedReviewer:
    def __init__(self, matched: bool, confidence: float = 0.9) -> None:
        self._reply = ModelReply(matched=matched, confidence=confidence, description="复核")
        self.calls = 0

    def judge(self, frames: Any, prompt: str) -> ModelReply:
        self.calls += 1
        return self._reply


class BrokenReviewer:
    def __init__(self) -> None:
        self.calls = 0

    def judge(self, frames: Any, prompt: str) -> ModelReply:
        self.calls += 1
        raise ModelError("复核模型不可用")


def session(
    *,
    reviewer: object = None,
    notifier: FakeNotifier | None = None,
    storage: FakeStorage | None = None,
    cooldown: float = 300.0,
    review_min_confidence: float = 0.0,
    review_on_failure: str = "reject",
) -> MonitorSession:
    return MonitorSession(
        rule=Rule(name="黑猫", kind="object", prompt="a black cat", cooldown_seconds=cooldown),
        video=FakeVideoSource([]),
        detector=FakeDetector({"a black cat": detection()}),
        model=FakeModelClient({}),
        notifier=notifier or FakeNotifier(),
        storage=storage or FakeStorage(),
        reviewer=reviewer,  # type: ignore[arg-type]
        review_min_confidence=review_min_confidence,
        review_on_failure=review_on_failure,
    )


class Test未开启复核:
    def test_不传复核模型时行为不变(self) -> None:
        notifier = FakeNotifier()
        monitor = session(notifier=notifier)
        event = monitor.tick(Frame(data=b"", timestamp=0.0))
        assert event is not None
        assert len(notifier.calls) == 1


class Test复核通过:
    def test_两个模型都成立才产生事件(self) -> None:
        reviewer = ScriptedReviewer(matched=True)
        notifier = FakeNotifier()
        monitor = session(reviewer=reviewer, notifier=notifier)
        event = monitor.tick(Frame(data=b"", timestamp=0.0))
        assert event is not None
        assert len(notifier.calls) == 1

    def test_复核被调用一次(self) -> None:
        reviewer = ScriptedReviewer(matched=True)
        session(reviewer=reviewer).tick(Frame(data=b"", timestamp=0.0))
        assert reviewer.calls == 1


class Test复核否决:
    def test_否决时不产生事件(self) -> None:
        reviewer = ScriptedReviewer(matched=False)
        monitor = session(reviewer=reviewer)
        assert monitor.tick(Frame(data=b"", timestamp=0.0)) is None

    def test_否决时不发通知(self) -> None:
        notifier = FakeNotifier()
        session(reviewer=ScriptedReviewer(matched=False), notifier=notifier).tick(
            Frame(data=b"", timestamp=0.0)
        )
        assert notifier.calls == []

    def test_否决时不落盘(self) -> None:
        storage = FakeStorage()
        session(reviewer=ScriptedReviewer(matched=False), storage=storage).tick(
            Frame(data=b"", timestamp=0.0)
        )
        assert storage.saved == []

    def test_否决写日志(self) -> None:
        LOG.clear()
        session(reviewer=ScriptedReviewer(matched=False)).tick(Frame(data=b"", timestamp=0.0))
        entries = [e for e in LOG.entries() if e.source == "review"]
        assert any("否决" in e.message for e in entries), entries

    def test_否决后冷却期内部反复调复核(self) -> None:
        """目标一直在场时，否决会消耗这次冷却，不会把复核模型打成刷屏。"""
        reviewer = ScriptedReviewer(matched=False)
        monitor = session(reviewer=reviewer, cooldown=300.0)
        for step in range(10):
            monitor.tick(Frame(data=b"", timestamp=float(step)))
        assert reviewer.calls == 1

    def test_冷却过后可以再试(self) -> None:
        """要过冷却期，且目标须先消失超过重现窗口才算新一次出现。"""
        reviewer = ScriptedReviewer(matched=False)
        monitor = session(reviewer=reviewer, cooldown=1.0)
        monitor.tick(Frame(data=b"", timestamp=0.0))
        monitor.tick(Frame(data=b"", timestamp=20.0))
        assert reviewer.calls == 2


class Test复核置信度门槛:
    def test_复核置信度低于门槛算否决(self) -> None:
        reviewer = ScriptedReviewer(matched=True, confidence=0.4)
        monitor = session(reviewer=reviewer, review_min_confidence=0.8)
        assert monitor.tick(Frame(data=b"", timestamp=0.0)) is None

    def test_复核置信度达标放行(self) -> None:
        reviewer = ScriptedReviewer(matched=True, confidence=0.9)
        monitor = session(reviewer=reviewer, review_min_confidence=0.8)
        assert monitor.tick(Frame(data=b"", timestamp=0.0)) is not None


class Test复核故障:
    def test_默认按否决处理(self) -> None:
        monitor = session(reviewer=BrokenReviewer(), review_on_failure="reject")
        assert monitor.tick(Frame(data=b"", timestamp=0.0)) is None

    def test_可配置为放行(self) -> None:
        notifier = FakeNotifier()
        monitor = session(
            reviewer=BrokenReviewer(), notifier=notifier, review_on_failure="accept"
        )
        assert monitor.tick(Frame(data=b"", timestamp=0.0)) is not None
        assert len(notifier.calls) == 1

    def test_故障写错误日志(self) -> None:
        LOG.clear()
        session(reviewer=BrokenReviewer()).tick(Frame(data=b"", timestamp=0.0))
        errors = [e for e in LOG.entries() if e.level == "error"]
        assert any("复核模型" in e.message for e in errors), errors


class Test配置:
    def test_默认关闭(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().review_enabled is False

    def test_默认故障按否决(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().review_on_failure == "reject"

    def test_开启但未配地址时明确报错(self) -> None:
        from llm_ipc_monitor.config import ConfigError, MonitorConfig
        from llm_ipc_monitor.serve import _reviewer

        with pytest.raises(ConfigError) as excinfo:
            _reviewer(MonitorConfig(review_enabled=True))
        assert "review_model_base_url" in str(excinfo.value)

    def test_关闭时不构造复核模型(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig
        from llm_ipc_monitor.serve import _reviewer

        assert _reviewer(MonitorConfig(review_enabled=False)) is None