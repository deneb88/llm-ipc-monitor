"""通知配置项 —— 验收测试。

需求：通知的渠道、地址、文案都不能写死在代码里，开源后使用者应当能改。
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from llm_ipc_monitor.adapters import FakeNotifier, ServerChanNotifier
from llm_ipc_monitor.config import MonitorConfig, load_config
from llm_ipc_monitor.domain import Alert, AlertCategory, Event, Frame
from llm_ipc_monitor.faults import FaultKind, FaultReporter
from llm_ipc_monitor.notify_text import NotifyTemplates


def make_event() -> Event:
    return Event(
        rule_name="盆栽监测",
        timestamp=1000.0,
        confidence=0.55,
        description="a potted plant",
        target_id="x#1",
        frame=Frame(data=b"", timestamp=1000.0),
    )


def sent(sendkey: str = "SCTplain1234", templates: NotifyTemplates | None = None) -> dict[str, list[str]]:
    captured: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"code": 0, "message": ""})

    notifier = ServerChanNotifier(
        sendkey,
        templates=templates,
        client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
    )
    notifier.notify(make_event())
    return parse_qs(captured[0].content.decode())


class Test默认文案:
    def test_默认标题(self) -> None:
        assert sent()["title"][0] == "监测触发：盆栽监测"

    def test_默认正文含任务与置信度(self) -> None:
        body = sent()["desp"][0]
        assert "盆栽监测" in body
        assert "0.55" in body

    def test_默认图片标签(self) -> None:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"code": 0})

        notifier = ServerChanNotifier(
            "SCTplain1234",
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        notifier.notify(make_event(), image_url="https://img.example.invalid/a.jpg")
        body = parse_qs(captured[0].content.decode())["desp"][0]
        assert "- 画面：" in body
        assert "a.jpg" in body


class Test自定义文案:
    def test_自定义标题模板(self) -> None:
        templates = NotifyTemplates(event_title="[ALERT] {rule_name} triggered")
        assert sent(templates=templates)["title"][0] == "[ALERT] 盆栽监测 triggered"

    def test_自定义正文模板(self) -> None:
        templates = NotifyTemplates(event_body="rule={rule_name} conf={confidence}")
        assert sent(templates=templates)["desp"][0] == "rule=盆栽监测 conf=0.55"

    def test_自定义图片标签(self) -> None:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"code": 0})

        notifier = ServerChanNotifier(
            "SCTplain1234",
            templates=NotifyTemplates(image_label="snapshot"),
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        notifier.notify(make_event(), image_url="https://img.example.invalid/a.jpg")
        assert "- snapshot：" in parse_qs(captured[0].content.decode())["desp"][0]

    def test_标题换行被压平(self) -> None:
        templates = NotifyTemplates(event_title="第一行\n第二行 {rule_name}")
        assert "\n" not in sent(templates=templates)["title"][0]

    def test_模板可含花括号转义(self) -> None:
        templates = NotifyTemplates(event_body="{{literal}} {rule_name}")
        assert sent(templates=templates)["desp"][0] == "{literal} 盆栽监测"


class Test故障与停止文案:
    def test_故障标题可配(self) -> None:
        notifier = FakeNotifier()
        FaultReporter(
            notifier, templates=NotifyTemplates(fault_title="FAULT: {kind}")
        ).report(FaultKind.VIDEO_OFFLINE, "掉线", 0.0)
        assert notifier.alerts[0].title == "FAULT: video_offline"

    def test_停止文案可配(self) -> None:
        from llm_ipc_monitor.adapters import FakeDetector, FakeModelClient, FakeStorage
        from llm_ipc_monitor.adapters import FakeVideoSource
        from llm_ipc_monitor.rules import Rule
        from llm_ipc_monitor.session import MonitorSession

        notifier = FakeNotifier()
        session = MonitorSession(
            rule=Rule(name="黑猫", kind="object", prompt="p"),
            video=FakeVideoSource([Frame(data=b"", timestamp=0.0)]),
            detector=FakeDetector({}),
            model=FakeModelClient({}),
            notifier=notifier,
            storage=FakeStorage(),
            duration_seconds=0.0,
            templates=NotifyTemplates(stop_title="STOP: {rule_name}", stop_body="used {duration}s"),
        )
        session.run()
        alert: Alert = notifier.alerts[0]
        assert alert.category is AlertCategory.LIFECYCLE
        assert alert.title == "STOP: 黑猫"
        assert alert.body == "used 0.0s"


class Test配置项:
    def test_默认渠道是_serverchan(self) -> None:
        assert MonitorConfig().notifier_kind == "serverchan"

    def test_配置能导出模板(self) -> None:
        config = MonitorConfig(notify_event_title="X {rule_name}")
        assert config.notify_templates().event_title == "X {rule_name}"

    def test_模板字段齐全(self) -> None:
        templates = MonitorConfig().notify_templates()
        for field in (
            "event_title",
            "event_body",
            "image_label",
            "fault_title",
            "stop_title",
            "stop_body",
        ):
            assert isinstance(getattr(templates, field), str)

    def test_超时与帧率可配(self) -> None:
        config = MonitorConfig(notifier_timeout_seconds=5.0, video_target_fps=25.0)
        assert config.notifier_timeout_seconds == 5.0
        assert config.video_target_fps == 25.0

    def test_从_toml_读取模板(self, tmp_path: object) -> None:
        from pathlib import Path

        path: Path = tmp_path / "c.toml"  # type: ignore[operator]
        path.write_text('notify_event_title = "自定义 {rule_name}"\n', encoding="utf-8")
        assert load_config(path).notify_event_title == "自定义 {rule_name}"


class Test渠道选择:
    def test_未知渠道给出明确错误(self) -> None:
        from llm_ipc_monitor.config import ConfigError
        from llm_ipc_monitor.serve import _notifier

        with pytest.raises(ConfigError) as excinfo:
            _notifier(MonitorConfig(notifier_kind="telegram", notifier_sendkey="k"))
        assert "notifier_kind" in str(excinfo.value)
