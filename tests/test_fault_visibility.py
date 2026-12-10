"""故障可见性与瞬时失败重试 —— 回归测试。

事故：model_unavailable 发了两条微信，但事后无从查证——
FaultReporter 既不写日志总线也不打印。同时单次超时会直接报警，
在模型服务被别的请求挤占时容易误报。
"""

from __future__ import annotations

import httpx
import pytest

from llm_ipc_monitor.adapters import FakeNotifier
from llm_ipc_monitor.adapters.model import ModelError, OpenAICompatModelClient
from llm_ipc_monitor.domain import AlertCategory, Frame
from llm_ipc_monitor.faults import FaultKind, FaultReporter
from llm_ipc_monitor.logbus import LOG


class Test故障落日志:
    def test_首次故障记错误日志(self) -> None:
        LOG.clear()
        reporter = FaultReporter(FakeNotifier(), notify_kinds=["video_offline"])
        reporter.report(FaultKind.MODEL_UNAVAILABLE, "模型服务返回 HTTP 503", 100.0)
        errors = [e for e in LOG.entries() if e.level == "error"]
        assert any("model_unavailable" in e.message for e in errors), errors

    def test_故障日志带原因(self) -> None:
        LOG.clear()
        reporter = FaultReporter(FakeNotifier(), notify_kinds=["video_offline"])
        reporter.report(FaultKind.MODEL_UNAVAILABLE, "模型服务返回 HTTP 503", 100.0)
        assert any("HTTP 503" in e.message for e in LOG.entries())

    def test_持续故障记警告日志(self) -> None:
        LOG.clear()
        reporter = FaultReporter(FakeNotifier(), repeat_seconds=1800)
        reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 0.0)
        reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 60.0)
        warns = [e for e in LOG.entries() if e.level == "warn"]
        assert any("仍在持续" in e.message for e in warns), warns

    def test_去重期内不再推微信(self) -> None:
        notifier = FakeNotifier()
        reporter = FaultReporter(notifier, repeat_seconds=1800)
        reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 0.0)
        reporter.report(FaultKind.VIDEO_OFFLINE, "掉线", 60.0)
        assert len(notifier.alerts) == 1

    def test_告警类型是故障(self) -> None:
        notifier = FakeNotifier()
        FaultReporter(notifier).report(FaultKind.VIDEO_OFFLINE, "x", 0.0)
        assert notifier.alerts[0].category is AlertCategory.FAULT


class Test模型故障只落日志:
    def test_模型不可用不推微信(self) -> None:
        notifier = FakeNotifier()
        FaultReporter(notifier).report(FaultKind.MODEL_UNAVAILABLE, "超时", 0.0)
        assert notifier.alerts == []

    def test_模型不可用仍然落日志(self) -> None:
        LOG.clear()
        FaultReporter(FakeNotifier()).report(FaultKind.MODEL_UNAVAILABLE, "超时", 0.0)
        assert any("model_unavailable" in e.message for e in LOG.entries())

    def test_摄像头离线仍然推微信(self) -> None:
        notifier = FakeNotifier()
        FaultReporter(notifier).report(FaultKind.VIDEO_OFFLINE, "掉线", 0.0)
        assert len(notifier.alerts) == 1

    def test_项目默认只通知摄像头离线(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().fault_notify_kinds == ["video_offline"]

    def test_可配置成全部通知(self) -> None:
        notifier = FakeNotifier()
        FaultReporter(
            notifier, notify_kinds=["video_offline", "model_unavailable"]
        ).report(FaultKind.MODEL_UNAVAILABLE, "超时", 0.0)
        assert len(notifier.alerts) == 1


class Test瞬时失败重试:
    def _client(self, handler: object, attempts: int = 2) -> OpenAICompatModelClient:
        client = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False)  # type: ignore[arg-type]
        return OpenAICompatModelClient(
            base_url="http://m.example.invalid/v1",
            api_key="k",
            model="m",
            attempts=attempts,
            client=client,
        )

    def _body(self) -> list[dict[str, object]]:
        return [{"role": "user", "content": "hi"}]

    def test_超时后重试成功(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("超时")
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "ok"}}]}
            )

        client = self._client(handler)
        assert client.complete("s", "u") == "ok"
        assert calls["n"] == 2

    def test_多次失败才抛错(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("超时")

        client = self._client(handler, attempts=2)
        with pytest.raises(ModelError):
            client.complete("s", "u")

    def test_重试有日志(self) -> None:
        LOG.clear()

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("拒绝")

        client = self._client(handler, attempts=2)
        with pytest.raises(ModelError):
            client.complete("s", "u")
        assert any("重试" in e.message for e in LOG.entries())

    def test_解析失败会重试一次(self) -> None:
        """模型偶发返回空内容或半截 JSON，重试一次通常能拿到正常输出。"""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json={"choices": [{"message": {"content": "不是 JSON"}}]})

        client = self._client(handler)
        frames = [Frame(data=b"x", timestamp=0.0)]
        with pytest.raises(ModelError):
            client.judge(frames, "p")
        assert calls["n"] == 2

    def test_重试成功后返回结果(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"matched": true, "confidence": 0.9, "description": "x"}'}}]},
            )

        client = self._client(handler)
        reply = client.judge([Frame(data=b"x", timestamp=0.0)], "p")
        assert reply.matched is True
        assert calls["n"] == 2

    def test_错误信息带诊断(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                    "usage": {"completion_tokens": 2560, "completion_tokens_details": {"reasoning_tokens": 2560}},
                },
            )

        client = self._client(handler)
        with pytest.raises(ModelError) as excinfo:
            client.judge([Frame(data=b"x", timestamp=0.0)], "p")
        message = str(excinfo.value)
        assert "finish=length" in message
        assert "max_tokens" in message

    def test_HTTP错误不重试(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(503)

        client = self._client(handler)
        with pytest.raises(ModelError):
            client.complete("s", "u")
        assert calls["n"] == 1

    def test_重试次数可配(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ReadTimeout("超时")

        client = self._client(handler, attempts=3)
        with pytest.raises(ModelError):
            client.complete("s", "u")
        assert calls["n"] == 3
