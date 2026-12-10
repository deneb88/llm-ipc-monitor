"""通知时间可读、语义事件补画检测框 —— 验收测试。"""

from __future__ import annotations

import re

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.domain import Detection, Event, Frame, ModelReply
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.notify_text import NotifyTemplates, format_time
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession


def make_event() -> Event:
    return Event(
        rule_name="木椅旁鞋子",
        timestamp=1796895190.3649366,
        confidence=0.9,
        description="a shoe",
        target_id="x#1",
        frame=Frame(data=b"", timestamp=1796895190.3649366),
    )


class Test通知时间可读:
    def test_默认正文是日期时间而非裸时间戳(self) -> None:
        body = NotifyTemplates().render_event_body(make_event())
        assert "1796895190" not in body
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", body), body

    def test_格式函数带年月日时分秒(self) -> None:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", format_time(0.0))

    def test_自定义模板仍可用裸时间戳(self) -> None:
        body = NotifyTemplates(event_body="ts={timestamp}").render_event_body(make_event())
        assert body == "ts=1796895190.3649366"

    def test_自定义模板可用可读时间(self) -> None:
        body = NotifyTemplates(event_body="at {time}").render_event_body(make_event())
        assert re.search(r"\d{4}-\d{2}-\d{2}", body)


class Test语义事件补画检测框:
    def _session(self, rule: Rule, detector: FakeDetector, notifier: FakeNotifier) -> MonitorSession:
        return MonitorSession(
            rule=rule,
            video=FakeVideoSource([]),
            detector=detector,
            model=FakeModelClient({rule.prompt: ModelReply(True, 0.9, "有人在喝水")}),
            notifier=notifier,
            storage=FakeStorage(),
        )

    def test_有_box_query_时补画(self) -> None:
        rule = Rule(
            name="喝水", kind="situation", prompt="是否有人在喝水", box_query="a person"
        )
        detector = FakeDetector(
            {"a person": [Detection(label="person", confidence=0.8, box=(0.1, 0.1, 0.5, 0.9), track_id=1)]}
        )
        event = self._session(rule, detector, FakeNotifier()).tick(Frame(data=b"", timestamp=0.0))
        assert event is not None
        assert event.boxes == ((0.1, 0.1, 0.5, 0.9),)

    def test_没配_box_query_时不变(self) -> None:
        rule = Rule(name="喝水", kind="situation", prompt="是否有人在喝水")
        detector = FakeDetector(
            {"a person": [Detection(label="person", confidence=0.8, box=(0.1, 0.1, 0.5, 0.9), track_id=1)]}
        )
        event = self._session(rule, detector, FakeNotifier()).tick(Frame(data=b"", timestamp=0.0))
        assert event is not None
        assert event.boxes == ()

    def test_检测不到时不报错(self) -> None:
        rule = Rule(name="喝水", kind="situation", prompt="p", box_query="a person")
        event = self._session(rule, FakeDetector({}), FakeNotifier()).tick(
            Frame(data=b"", timestamp=0.0)
        )
        assert event is not None
        assert event.boxes == ()

    def test_补画结果进入通知(self) -> None:
        rule = Rule(name="喝水", kind="situation", prompt="p", box_query="a person")
        detector = FakeDetector(
            {"a person": [Detection(label="person", confidence=0.8, box=(0.2, 0.2, 0.6, 0.9), track_id=1)]}
        )
        notifier = FakeNotifier()
        self._session(rule, detector, notifier).tick(Frame(data=b"", timestamp=0.0))
        assert notifier.calls[0].boxes == ((0.2, 0.2, 0.6, 0.9),)

    def test_补画写日志(self) -> None:
        LOG.clear()
        rule = Rule(name="喝水", kind="situation", prompt="p", box_query="a person")
        detector = FakeDetector(
            {"a person": [Detection(label="person", confidence=0.8, box=(0.1, 0.1, 0.5, 0.9), track_id=1)]}
        )
        self._session(rule, detector, FakeNotifier()).tick(Frame(data=b"", timestamp=0.0))
        assert any("补画" in e.message for e in LOG.entries())


class Test复核日志醒目:
    def _run(self, matched: bool) -> None:
        class Reviewer:
            def judge(self, frames: object, prompt: str) -> ModelReply:
                return ModelReply(matched=matched, confidence=0.9, description="复核")

        monitor = MonitorSession(
            rule=Rule(name="黑猫", kind="object", prompt="a black cat"),
            video=FakeVideoSource([]),
            detector=FakeDetector(
                {
                    "a black cat": [
                        Detection(label="cat", confidence=0.9, box=(0.1, 0.1, 0.3, 0.3), track_id=1)
                    ]
                }
            ),
            model=FakeModelClient({}),
            notifier=FakeNotifier(),
            storage=FakeStorage(),
            reviewer=Reviewer(),  # type: ignore[arg-type]
        )
        LOG.clear()
        monitor.tick(Frame(data=b"", timestamp=0.0))

    def test_复核日志用独立来源(self) -> None:
        self._run(matched=True)
        assert any(e.source == "review" for e in LOG.entries())

    def test_通过时用警告级(self) -> None:
        self._run(matched=True)
        entry = next(e for e in LOG.entries() if e.source == "review")
        assert entry.level == "warn"
        assert "通过" in entry.message

    def test_否决时用错误级(self) -> None:
        self._run(matched=False)
        entry = next(e for e in LOG.entries() if e.source == "review")
        assert entry.level == "error"
        assert "否决" in entry.message
