"""OpenAI 兼容的模型接口适配器。

系统不区分本地与云：只认「模型服务地址 + API Key」，按 OpenAI 兼容格式发请求。
画面是否离开内网完全由使用者填的地址决定，这里不做任何拦截。
"""

from __future__ import annotations

import base64
import json
import re
import time
from collections.abc import Sequence
from typing import Any

import httpx

from the_watchman.domain import Frame, ModelReply
from the_watchman.logbus import LOG

__all__ = ["ModelError", "OpenAICompatModelClient"]

IMAGE_MIME = "image/jpeg"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)

SYSTEM_PROMPT = (
    "你是画面监测判定器。根据给定的时序画面与监测描述，判断当前情形是否满足描述。"
    "只输出一个 JSON 对象，不要输出任何其他内容。字段："
    "matched（布尔，是否满足）、confidence（0 到 1 的置信度）、"
    "description（一句话中文描述你看到的依据）。"
)


class ModelError(RuntimeError):
    """模型调用失败。"""


def _data_uri(frame: Frame) -> str:
    encoded = base64.b64encode(frame.data).decode("ascii")
    return f"data:{IMAGE_MIME};base64,{encoded}"


def _parse(content: str) -> ModelReply:
    text = _FENCE.sub("", content).strip()
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelError(f"模型返回的内容无法解析为 JSON：{text[:200]}") from exc
    if not isinstance(payload, dict):
        raise ModelError("模型返回的 JSON 不是对象")
    missing = {"matched", "confidence", "description"} - payload.keys()
    if missing:
        raise ModelError(f"模型返回缺少字段：{sorted(missing)}")
    try:
        matched = bool(payload["matched"])
        confidence = float(payload["confidence"])
        description = str(payload["description"])
    except (TypeError, ValueError) as exc:
        raise ModelError(f"模型返回的字段类型不对：{exc}") from exc
    return ModelReply(
        matched=matched,
        confidence=min(1.0, max(0.0, confidence)),
        description=description,
    )


class OpenAICompatModelClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._client = client or httpx.Client(timeout=timeout, trust_env=False)

    def judge(self, frames: Sequence[Frame], prompt: str) -> ModelReply:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        content.extend(
            {"type": "image_url", "image_url": {"url": _data_uri(frame)}} for frame in frames
        )
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
        }
        LOG.emit("model", f"送 {len(frames)} 帧给模型判定：{prompt}", frames=len(frames))
        started = time.perf_counter()
        raw = self._post(body)
        reply = _parse(raw)
        LOG.emit(
            "model",
            f"模型回复 matched={reply.matched} 置信度 {reply.confidence:.2f} "
            f"（{(time.perf_counter() - started) * 1000:.0f} ms）：{reply.description}",
            matched=reply.matched,
            confidence=round(reply.confidence, 2),
        )
        return reply

    def complete(self, system: str, user: str) -> str:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        return self._post(body)

    def _post(self, body: dict[str, Any]) -> str:
        try:
            response = self._client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=body,
            )
        except httpx.TimeoutException as exc:
            raise ModelError(f"模型调用超时：{exc}") from exc
        except httpx.HTTPError as exc:
            raise ModelError(f"模型调用失败：{exc}") from exc

        if response.status_code >= 400:
            raise ModelError(f"模型服务返回 HTTP {response.status_code}")

        try:
            payload = response.json()
            content_text = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"模型响应结构异常：{exc}") from exc

        if not isinstance(content_text, str):
            raise ModelError("模型响应的 content 不是字符串")
        return content_text
