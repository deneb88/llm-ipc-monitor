"""008 通知渠道（可插拔与 Server酱文字通知）—— 验收测试。

对应任务验收标准：
1. 事件成立时通知适配器被调用恰好一次，冷却期内调用 0 次
2. 请求格式符合 Server酱官方接口，成功判据为返回 JSON 的 code 为 0
3. SendKey 以 sctp 开头时走正确端点
4. 更换通知适配器不改动事件逻辑
5. 凭据只从配置读取，不硬编码、不写入日志
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
    ServerChanNotifier,
)
from llm_ipc_monitor.adapters.serverchan import DEFAULT_ENDPOINT, NotifyError
from llm_ipc_monitor.domain import Detection, Event, Frame
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession

SOURCE = Path("src/llm_ipc_monitor/adapters/serverchan.py")


def make_event(rule_name: str = "黑猫") -> Event:
    return Event(
        rule_name=rule_name,
        timestamp=1000.0,
        confidence=0.87,
        description="cat",
        target_id="cat#1",
        frame=Frame(data=b"", timestamp=1000.0),
    )


def notifier_with(
    handler: object,
) -> tuple[ServerChanNotifier, list[httpx.Request]]:
    captured: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)  # type: ignore[operator]

    client = httpx.Client(transport=httpx.MockTransport(_handle), trust_env=False)
    return ServerChanNotifier("SCTplainkey123", client=client), captured


def form(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.content.decode())


def ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "message": ""})


class Test请求格式:
    def test_标题不含换行(self) -> None:
        notifier, captured = notifier_with(ok)
        notifier.notify(make_event("多行\n规则名"))
        title = form(captured[0])["title"][0]
        assert "\n" not in title
        assert "\r" not in title

    def test_正文包含任务名与置信度(self) -> None:
        notifier, captured = notifier_with(ok)
        notifier.notify(make_event())
        body = form(captured[0])["desp"][0]
        assert "黑猫" in body
        assert "0.87" in body

    def test_默认端点(self) -> None:
        notifier = ServerChanNotifier("SCTplainkey123")
        assert notifier.url() == f"{DEFAULT_ENDPOINT}/SCTplainkey123.send"

    def test_端点可配置(self) -> None:
        notifier = ServerChanNotifier("SCTplainkey123", endpoint="https://example.invalid")
        assert notifier.url() == "https://example.invalid/SCTplainkey123.send"


class Test成功判据:
    def test_code为零视为成功(self) -> None:
        notifier, _ = notifier_with(ok)
        notifier.notify(make_event())

    def test_code非零抛出错误(self) -> None:
        def bad(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"code": 40001, "message": "额度不足"})

        notifier, _ = notifier_with(bad)
        with pytest.raises(NotifyError) as excinfo:
            notifier.notify(make_event())
        assert "额度不足" in str(excinfo.value)

    def test_HTTP错误抛出错误(self) -> None:
        def bad(_: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        notifier, _ = notifier_with(bad)
        with pytest.raises(NotifyError):
            notifier.notify(make_event())

    def test_非JSON响应抛出错误(self) -> None:
        def bad(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="不是 JSON")

        notifier, _ = notifier_with(bad)
        with pytest.raises(NotifyError):
            notifier.notify(make_event())


class TestSctp端点:
    def test_sctp前缀走push端点(self) -> None:
        notifier = ServerChanNotifier("sctp12345tABCDEF")
        assert notifier.url() == "https://12345.push.ft07.com/send/sctp12345tABCDEF.send"

    def test_sctp前缀无法解析uid时报错且不泄露密钥(self) -> None:
        notifier = ServerChanNotifier("sctp_no_uid_here")
        with pytest.raises(NotifyError) as excinfo:
            notifier.url()
        assert "sctp_no_uid_here" not in str(excinfo.value)


class Test调用次数:
    def _session(self, rule: Rule, frames: list[Frame], notifier: FakeNotifier) -> MonitorSession:
        detector = FakeDetector(
            {
                "a black cat": [
                    Detection(
                        label="cat", confidence=0.9, box=(0.0, 0.0, 0.1, 0.1), track_id=1
                    )
                ]
            }
        )
        return MonitorSession(
            rule=rule,
            video=FakeVideoSource(frames),
            detector=detector,
            model=FakeModelClient({}),
            notifier=notifier,
            storage=FakeStorage(),
        )

    def test_事件成立时调用恰好一次(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        frames = [Frame(data=b"", timestamp=float(t)) for t in range(3)]
        notifier = FakeNotifier()
        self._session(rule, frames, notifier).run()
        assert len(notifier.calls) == 1

    def test_冷却期内调用零次(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat", cooldown_seconds=300.0)
        frames = [Frame(data=b"", timestamp=t) for t in (0.0, 1.0, 20.0, 40.0)]
        notifier = FakeNotifier()
        self._session(rule, frames, notifier).run()
        assert len(notifier.calls) == 1

    def test_更换通知适配器不改动事件内容(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        frames = [Frame(data=b"", timestamp=0.0)]
        first, second = FakeNotifier(), FakeNotifier()
        self._session(rule, frames, first).run()
        self._session(rule, frames, second).run()
        assert first.calls[0].rule_name == second.calls[0].rule_name
        assert first.calls[0].confidence == second.calls[0].confidence


class Test凭据卫生:
    def test_密钥不出现在_repr(self) -> None:
        notifier = ServerChanNotifier("SCTsupersecretkey")
        assert "SCTsupersecretkey" not in repr(notifier)

    def test_源码中没有硬编码密钥(self) -> None:
        source = SOURCE.read_text(encoding="utf-8")
        assert re.search(r"SCT[A-Za-z0-9]{10,}", source) is None
