"""002 最小端到端闭环（全部假实现）—— 验收测试。

对应任务验收标准：
1. 命令行可跑通一次完整链路，产出 1 个事件
2. 假通知适配器被调用恰好 1 次
3. 更换任一适配器实现时，判定与事件逻辑无需改动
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
from llm_ipc_monitor.domain import Detection, Frame, ModelReply
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession


def frame(timestamp: float) -> Frame:
    return Frame(data=b"fake", timestamp=timestamp)


class Test具象监测链路:
    def test_命中时产出事件并通知一次(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        video = FakeVideoSource([frame(0.0), frame(1.0), frame(2.0)])
        detector = FakeDetector(
            {
                "a black cat": [
                    Detection(label="cat", confidence=0.9, box=(0.1, 0.1, 0.2, 0.2), track_id=1)
                ]
            }
        )
        notifier = FakeNotifier()
        storage = FakeStorage()

        session = MonitorSession(
            rule=rule,
            video=video,
            detector=detector,
            model=FakeModelClient({}),
            notifier=notifier,
            storage=storage,
        )
        events = session.run()

        assert len(events) == 1
        assert len(notifier.calls) == 1
        assert len(storage.saved) == 1
        assert events[0].rule_name == "黑猫"

    def test_未命中时不产出事件(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        video = FakeVideoSource([frame(0.0), frame(1.0)])
        detector = FakeDetector({"a black cat": []})
        notifier = FakeNotifier()

        session = MonitorSession(
            rule=rule,
            video=video,
            detector=detector,
            model=FakeModelClient({}),
            notifier=notifier,
            storage=FakeStorage(),
        )
        assert session.run() == []
        assert notifier.calls == []

    def test_低于阈值不产出事件(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat", min_confidence=0.8)
        video = FakeVideoSource([frame(0.0)])
        detector = FakeDetector(
            {
                "a black cat": [
                    Detection(label="cat", confidence=0.4, box=(0.0, 0.0, 0.1, 0.1), track_id=1)
                ]
            }
        )
        notifier = FakeNotifier()

        session = MonitorSession(
            rule=rule,
            video=video,
            detector=detector,
            model=FakeModelClient({}),
            notifier=notifier,
            storage=FakeStorage(),
        )
        assert session.run() == []
        assert notifier.calls == []


class Test语义判断链路:
    def test_模型判定命中时产出事件(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="婴儿是否有危险姿势")
        video = FakeVideoSource([frame(0.0)])
        model = FakeModelClient(
            {"婴儿是否有危险姿势": ModelReply(matched=True, confidence=0.85, description="趴卧")}
        )
        notifier = FakeNotifier()

        session = MonitorSession(
            rule=rule,
            video=video,
            detector=FakeDetector({}),
            model=model,
            notifier=notifier,
            storage=FakeStorage(),
        )
        events = session.run()

        assert len(events) == 1
        assert len(notifier.calls) == 1
        assert events[0].confidence == 0.85
        assert events[0].description == "趴卧"

    def test_模型判定未命中时不产出事件(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="婴儿是否有危险姿势")
        video = FakeVideoSource([frame(0.0)])
        model = FakeModelClient(
            {"婴儿是否有危险姿势": ModelReply(matched=False, confidence=0.1, description="正常")}
        )
        notifier = FakeNotifier()

        session = MonitorSession(
            rule=rule,
            video=video,
            detector=FakeDetector({}),
            model=model,
            notifier=notifier,
            storage=FakeStorage(),
        )
        assert session.run() == []
        assert notifier.calls == []


class Test适配器可替换:
    def test_更换通知适配器不改动判定与事件(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        detector = FakeDetector(
            {
                "a black cat": [
                    Detection(label="cat", confidence=0.9, box=(0.1, 0.1, 0.2, 0.2), track_id=1)
                ]
            }
        )

        def build(notifier: FakeNotifier) -> MonitorSession:
            return MonitorSession(
                rule=rule,
                video=FakeVideoSource([frame(0.0)]),
                detector=detector,
                model=FakeModelClient({}),
                notifier=notifier,
                storage=FakeStorage(),
            )

        first = FakeNotifier()
        second = FakeNotifier()
        build(first).run()
        build(second).run()

        assert first.calls[0].rule_name == second.calls[0].rule_name
        assert first.calls[0].confidence == second.calls[0].confidence


class Test命令行:
    def test_演示命令跑通并产出事件(self, capsys: object) -> None:
        from llm_ipc_monitor.demo import run_fake_demo

        events = run_fake_demo()
        assert len(events) == 1
