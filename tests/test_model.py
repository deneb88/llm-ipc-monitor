"""005 模型接口替换与语义判断最小版 —— 验收测试。

对应任务验收标准：
1. 模型能接受多帧时序窗口输入，并返回置信度与描述
2. 超时与错误码时任务进入可恢复的失败状态，不静默
"""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from llm_ipc_monitor.adapters import OpenAICompatModelClient
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.domain import Frame

PROMPT = "婴儿是否有危险姿势"


def frames(count: int) -> list[Frame]:
    return [Frame(data=b"\xff\xd8fake-jpeg", timestamp=float(i)) for i in range(count)]


def client_with(
    handler: object,
) -> tuple[OpenAICompatModelClient, list[httpx.Request]]:
    captured: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)  # type: ignore[operator]

    transport = httpx.MockTransport(_handle)
    client = httpx.Client(transport=transport, trust_env=False)
    return (
        OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="secret-key",
            model="test-model",
            client=client,
        ),
        captured,
    )


def reply(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}]},
    )


def good(_: httpx.Request) -> httpx.Response:
    return reply('{"matched": true, "confidence": 0.85, "description": "趴卧"}')


class Test请求格式:
    def test_使用_openai_兼容的_chat_completions_路径(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(1), PROMPT)
        assert captured[0].url.path.endswith("/chat/completions")

    def test_携带认证头(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(1), PROMPT)
        assert captured[0].headers["authorization"] == "Bearer secret-key"

    def test_多帧全部作为图片发送(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(3), PROMPT)
        payload = json.loads(captured[0].content)
        content = payload["messages"][-1]["content"]
        images = [item for item in content if item["type"] == "image_url"]
        assert len(images) == 3

    def test_图片以_data_uri_发送(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(1), PROMPT)
        payload = json.loads(captured[0].content)
        content = payload["messages"][-1]["content"]
        url = next(item for item in content if item["type"] == "image_url")["image_url"]["url"]
        assert url.startswith("data:image/jpeg;base64,")
        encoded = url.split(",", 1)[1]
        assert base64.b64decode(encoded) == b"\xff\xd8fake-jpeg"

    def test_提示词随请求发送(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(1), PROMPT)
        payload = json.loads(captured[0].content)
        assert PROMPT in json.dumps(payload, ensure_ascii=False)

    def test_模型名可配置(self) -> None:
        client, captured = client_with(good)
        client.judge(frames(1), PROMPT)
        assert json.loads(captured[0].content)["model"] == "test-model"


class Test回复解析:
    def test_解析标准_json(self) -> None:
        client, _ = client_with(good)
        result = client.judge(frames(1), PROMPT)
        assert result.matched is True
        assert result.confidence == 0.85
        assert result.description == "趴卧"

    def test_解析被代码块包裹的_json(self) -> None:
        def wrapped(_: httpx.Request) -> httpx.Response:
            return reply(
                '```json\n{"matched": false, "confidence": 0.2, "description": "正常"}\n```'
            )

        client, _ = client_with(wrapped)
        result = client.judge(frames(1), PROMPT)
        assert result.matched is False
        assert result.confidence == 0.2

    def test_置信度超出范围被收敛(self) -> None:
        def out_of_range(_: httpx.Request) -> httpx.Response:
            return reply('{"matched": true, "confidence": 1.7, "description": "x"}')

        client, _ = client_with(out_of_range)
        assert client.judge(frames(1), PROMPT).confidence == 1.0

    def test_置信度为负被收敛(self) -> None:
        def negative(_: httpx.Request) -> httpx.Response:
            return reply('{"matched": true, "confidence": -0.5, "description": "x"}')

        client, _ = client_with(negative)
        assert client.judge(frames(1), PROMPT).confidence == 0.0

    def test_无法解析时抛出错误(self) -> None:
        def garbage(_: httpx.Request) -> httpx.Response:
            return reply("我不知道")

        client, _ = client_with(garbage)
        with pytest.raises(ModelError):
            client.judge(frames(1), PROMPT)

    def test_缺少字段时抛出错误(self) -> None:
        def incomplete(_: httpx.Request) -> httpx.Response:
            return reply('{"matched": true}')

        client, _ = client_with(incomplete)
        with pytest.raises(ModelError):
            client.judge(frames(1), PROMPT)


class Test失败可观测:
    def test_超时抛出错误(self) -> None:
        def timeout(_: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("超时")

        client, _ = client_with(timeout)
        with pytest.raises(ModelError) as excinfo:
            client.judge(frames(1), PROMPT)
        assert "超时" in str(excinfo.value)

    def test_连接失败抛出错误(self) -> None:
        def refused(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("连接被拒绝")

        client, _ = client_with(refused)
        with pytest.raises(ModelError):
            client.judge(frames(1), PROMPT)

    def test_HTTP错误抛出错误(self) -> None:
        def bad(_: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="服务不可用")

        client, _ = client_with(bad)
        with pytest.raises(ModelError) as excinfo:
            client.judge(frames(1), PROMPT)
        assert "503" in str(excinfo.value)

    def test_响应结构异常抛出错误(self) -> None:
        def malformed(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"unexpected": True})

        client, _ = client_with(malformed)
        with pytest.raises(ModelError):
            client.judge(frames(1), PROMPT)


class Test地址归一化:
    """很多人会把完整端点当 base_url 填进来，拼上后缀就成了 /chat/completions/chat/completions。"""

    def test_完整端点被剥掉后缀(self) -> None:
        from llm_ipc_monitor.adapters.model import normalize_base_url

        assert (
            normalize_base_url("https://api.example.invalid/v4/chat/completions")
            == "https://api.example.invalid/v4"
        )

    def test_普通_base_不变(self) -> None:
        from llm_ipc_monitor.adapters.model import normalize_base_url

        assert normalize_base_url("https://api.example.invalid/v4") == "https://api.example.invalid/v4"

    def test_结尾斜杠被去掉(self) -> None:
        from llm_ipc_monitor.adapters.model import normalize_base_url

        assert normalize_base_url("https://api.example.invalid/v4///") == "https://api.example.invalid/v4"

    def test_客户端实际拼接正确(self) -> None:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return reply('{"matched": true, "confidence": 0.9, "description": "x"}')

        client = OpenAICompatModelClient(
            base_url="https://api.example.invalid/v4/chat/completions",
            api_key="k",
            model="m",
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        client.judge(frames(1), PROMPT)
        assert captured[0].url.path == "/v4/chat/completions"


class Test凭据卫生:
    def test_密钥不出现在_repr(self) -> None:
        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="super-secret",
            model="test-model",
        )
        assert "super-secret" not in repr(client)


class Test生成参数:
    """推理链是耗时主因：同一画面开推理 5713ms/407 token，关掉 1151ms/0 token。"""

    def test_项目默认保留少量推理(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().model_reasoning_effort == "low"

    def test_默认生成上限为正(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().model_max_tokens > 0

    def _client(self, **kwargs: object) -> tuple[OpenAICompatModelClient, list[httpx.Request]]:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return reply('{"matched": true, "confidence": 0.9, "description": "x"}')

        client = httpx.Client(transport=httpx.MockTransport(handle), trust_env=False)
        return (
            OpenAICompatModelClient(
                base_url="http://model.example.invalid/v1",
                api_key="k",
                model="m",
                client=client,
                **kwargs,  # type: ignore[arg-type]
            ),
            captured,
        )

    def test_默认不发送生成限制(self) -> None:
        client, captured = self._client()
        client.judge(frames(1), PROMPT)
        body = json.loads(captured[0].content)
        assert "reasoning_effort" not in body
        assert "max_tokens" not in body

    def test_可发送推理强度(self) -> None:
        client, captured = self._client(reasoning_effort="none")
        client.judge(frames(1), PROMPT)
        assert json.loads(captured[0].content)["reasoning_effort"] == "none"

    def test_可发送生成上限(self) -> None:
        client, captured = self._client(max_tokens=256)
        client.judge(frames(1), PROMPT)
        assert json.loads(captured[0].content)["max_tokens"] == 256

    def test_上限为零时不发送(self) -> None:
        client, captured = self._client(max_tokens=0)
        client.judge(frames(1), PROMPT)
        assert "max_tokens" not in json.loads(captured[0].content)

    def test_文本补全用更宽松的上限(self) -> None:
        """规则 JSON 很长，判定用的上限套到这边会把输出截断。"""
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return reply("ok")

        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="k",
            model="m",
            reasoning_effort="none",
            max_tokens=64,
            draft_max_tokens=4096,
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        client.complete("sys", "user")
        body = json.loads(captured[0].content)
        assert body["reasoning_effort"] == "none"
        assert body["max_tokens"] == 4096

    def test_判定仍用较小的上限(self) -> None:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return reply('{"matched": true, "confidence": 0.9, "description": "x"}')

        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="k",
            model="m",
            max_tokens=2560,
            draft_max_tokens=10240,
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        client.judge(frames(1), PROMPT)
        assert json.loads(captured[0].content)["max_tokens"] == 2560

    def test_默认上限足够宽松(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig()
        assert config.model_draft_max_tokens >= 10000
        assert config.model_max_tokens >= 2000


class Test耗时日志:
    def test_日志带_token_明细(self) -> None:
        from llm_ipc_monitor.logbus import LOG

        LOG.clear()

        def handle(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"matched": true, "confidence": 0.9, "description": "x"}'}}],
                    "usage": {
                        "prompt_tokens": 351,
                        "completion_tokens": 444,
                        "completion_tokens_details": {"reasoning_tokens": 407},
                    },
                },
            )

        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="k",
            model="m",
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        client.judge(frames(1), PROMPT)
        messages = [entry.message for entry in LOG.entries() if entry.source == "model"]
        assert any("推理=407" in text for text in messages), messages

    def test_没有推理时不显示推理字段(self) -> None:
        from llm_ipc_monitor.logbus import LOG

        LOG.clear()

        def handle(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"matched": false, "confidence": 0.2, "description": "y"}'}}],
                    "usage": {
                        "prompt_tokens": 351,
                        "completion_tokens": 42,
                        "completion_tokens_details": {"reasoning_tokens": 0},
                    },
                },
            )

        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="k",
            model="m",
            client=httpx.Client(transport=httpx.MockTransport(handle), trust_env=False),
        )
        client.judge(frames(1), PROMPT)
        messages = [entry.message for entry in LOG.entries() if entry.source == "model"]
        assert any("out=42" in text and "推理" not in text for text in messages), messages
