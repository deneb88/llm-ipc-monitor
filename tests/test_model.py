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

from the_watchman.adapters import OpenAICompatModelClient
from the_watchman.adapters.model import ModelError
from the_watchman.domain import Frame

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


class Test凭据卫生:
    def test_密钥不出现在_repr(self) -> None:
        client = OpenAICompatModelClient(
            base_url="http://model.example.invalid/v1",
            api_key="super-secret",
            model="test-model",
        )
        assert "super-secret" not in repr(client)
