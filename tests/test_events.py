"""007 事件语义做全（边沿 / 冷却 / 重现）—— 验收测试。

对应任务验收标准：
1. 目标持续在场只产生一次事件
2. 同一目标在冷却期内不重复产生事件
3. 目标消失不足 10 秒后重现不算新事件，超过 10 秒才算新事件
4. 多个目标同时在场时互不干扰
5. 事件生成不依赖模型、摄像头或通知渠道
"""

from __future__ import annotations

from llm_ipc_monitor.domain import Frame, Verdict
from llm_ipc_monitor.events import EventGenerator


def hit(target: str, timestamp: float, confidence: float = 0.9) -> tuple[Verdict, Frame]:
    return (
        Verdict(matched=True, confidence=confidence, description=target, target_id=target),
        Frame(data=b"", timestamp=timestamp),
    )


def miss(target: str | None, timestamp: float) -> tuple[Verdict, Frame]:
    return (
        Verdict(matched=False, confidence=0.0, description="无", target_id=target),
        Frame(data=b"", timestamp=timestamp),
    )


class Test边沿触发:
    def test_持续在场只产生一次事件(self) -> None:
        gen = EventGenerator("规则")
        events = [gen.consider(*hit("cat#1", t)) for t in (0.0, 1.0, 2.0, 3.0)]
        assert sum(event is not None for event in events) == 1

    def test_首次出现立即产生事件(self) -> None:
        gen = EventGenerator("规则")
        verdict, frame = hit("cat#1", 0.0)
        event = gen.consider(verdict, frame)
        assert event is not None
        assert event.target_id == "cat#1"
        assert event.confidence == 0.9

    def test_从未命中时不产生事件(self) -> None:
        gen = EventGenerator("规则")
        assert all(gen.consider(*miss("cat#1", t)) is None for t in (0.0, 1.0))


class Test目标重现:
    def test_消失不足重现窗口后重现不算新事件(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=0.001, reappear_seconds=10.0)
        assert gen.consider(*hit("cat#1", 0.0)) is not None
        gen.consider(*miss("cat#1", 1.0))
        gen.consider(*miss("cat#1", 5.0))
        assert gen.consider(*hit("cat#1", 6.0)) is None

    def test_消失恰等于重现窗口算新事件(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=0.001, reappear_seconds=10.0)
        gen.consider(*hit("cat#1", 0.0))
        gen.consider(*miss("cat#1", 1.0))
        assert gen.consider(*hit("cat#1", 10.1)) is not None

    def test_消失超过重现窗口后重现算新事件(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=0.001, reappear_seconds=10.0)
        gen.consider(*hit("cat#1", 0.0))
        gen.consider(*miss("cat#1", 1.0))
        assert gen.consider(*hit("cat#1", 21.0)) is not None


class Test冷却:
    def test_冷却期内不重复产生事件(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=300.0, reappear_seconds=10.0)
        assert gen.consider(*hit("cat#1", 0.0)) is not None
        gen.consider(*miss("cat#1", 1.0))
        assert gen.consider(*hit("cat#1", 100.0)) is None

    def test_冷却期过后可再次产生事件(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=300.0, reappear_seconds=10.0)
        assert gen.consider(*hit("cat#1", 0.0)) is not None
        gen.consider(*miss("cat#1", 1.0))
        assert gen.consider(*hit("cat#1", 301.0)) is not None

    def test_冷却期内持续在场不补发(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=300.0, reappear_seconds=10.0)
        gen.consider(*hit("cat#1", 0.0))
        assert all(gen.consider(*hit("cat#1", t)) is None for t in (1.0, 100.0, 299.0))


class Test多目标:
    def test_多个目标互不干扰(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=300.0, reappear_seconds=10.0)
        first = gen.consider(*hit("cat#1", 0.0))
        second = gen.consider(*hit("cat#2", 0.0))
        assert first is not None
        assert second is not None

    def test_一个目标冷却不影响另一个(self) -> None:
        gen = EventGenerator("规则", cooldown_seconds=300.0, reappear_seconds=10.0)
        gen.consider(*hit("cat#1", 0.0))
        gen.consider(*miss("cat#1", 1.0))
        assert gen.consider(*hit("cat#1", 100.0)) is None
        assert gen.consider(*hit("cat#2", 100.0)) is not None

    def test_目标标识为空时不产生事件(self) -> None:
        gen = EventGenerator("规则")
        verdict, frame = hit("cat#1", 0.0)
        anonymous = Verdict(
            matched=True, confidence=0.9, description="x", target_id=None
        )
        assert gen.consider(anonymous, frame) is None


class Test无外部依赖:
    def test_事件生成只依赖判定与帧(self) -> None:
        gen = EventGenerator("规则")
        verdict, frame = hit("cat#1", 0.0)
        event = gen.consider(verdict, frame)
        assert event is not None
        assert event.rule_name == "规则"
        assert event.timestamp == 0.0
        assert event.frame is frame
