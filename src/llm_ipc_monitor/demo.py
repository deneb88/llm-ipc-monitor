"""``python -m llm_ipc_monitor.demo``：用假实现跑通一次完整链路。"""

from __future__ import annotations

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.domain import Detection, Event, Frame
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession

__all__ = ["run_fake_demo"]


def run_fake_demo() -> list[Event]:
    rule = Rule(name="演示目标", kind="object", prompt="a black cat")
    frames = [Frame(data=b"fake", timestamp=float(index)) for index in range(3)]
    detector = FakeDetector(
        {
            "a black cat": [
                Detection(
                    label="cat",
                    confidence=0.9,
                    box=(0.1, 0.1, 0.2, 0.2),
                    track_id=1,
                )
            ]
        }
    )
    notifier = FakeNotifier()
    session = MonitorSession(
        rule=rule,
        video=FakeVideoSource(frames),
        detector=detector,
        model=FakeModelClient({}),
        notifier=notifier,
        storage=FakeStorage(),
    )
    return session.run()


def main() -> int:
    events = run_fake_demo()
    for event in events:
        print(
            f"事件：{event.rule_name} t={event.timestamp} "
            f"置信度={event.confidence} 目标={event.target_id} 描述={event.description}"
        )
    print(f"共产出 {len(events)} 个事件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
