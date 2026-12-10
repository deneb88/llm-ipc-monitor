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

from llm_ipc_monitor.domain import Frame, ModelReply
from llm_ipc_monitor.logbus import LOG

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


def normalize_base_url(url: str) -> str:
    """容忍把完整端点当 base_url 填进来。

    很多人会把 ``…/v4/chat/completions`` 整个粘进来，拼上我们自己的后缀
    就变成 ``…/chat/completions/chat/completions``。
    """
    cleaned = url.strip().rstrip("/")
    suffix = "/chat/completions"
    if cleaned.endswith(suffix):
        cleaned = cleaned[: -len(suffix)].rstrip("/")
    return cleaned


def _parse(content: str) -> ModelReply:
    text = _FENCE.sub("", content).strip()
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        hint = ""
        if "Unterminated" in str(exc):
            hint = "（输出被 max_tokens 截断，调大对应上限）"
        raise ModelError(f"模型返回的内容无法解析为 JSON{hint}：{text[:200]}") from exc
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
        reasoning_effort: str = "",
        max_tokens: int = 0,
        draft_max_tokens: int = 1024,
        attempts: int = 2,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = normalize_base_url(base_url)
        self._api_key = api_key
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._max_tokens = max_tokens
        self._draft_max_tokens = draft_max_tokens
        self._attempts = max(1, attempts)
        self._client = client or httpx.Client(timeout=timeout, trust_env=False)

    def _body(self, messages: list[dict[str, Any]], limit: int) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self._model, "messages": messages}
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        if limit:
            body["max_tokens"] = limit
        return body

    def judge(self, frames: Sequence[Frame], prompt: str) -> ModelReply:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        content.extend(
            {"type": "image_url", "image_url": {"url": _data_uri(frame)}} for frame in frames
        )
        body = self._body(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            limit=self._max_tokens,
        )
        LOG.emit("model", f"送 {len(frames)} 帧给模型判定：{prompt}", frames=len(frames))

        last_error: ModelError | None = None
        for attempt in range(1, self._attempts + 1):
            started = time.perf_counter()
            payload = self._post(body)
            elapsed_ms = (time.perf_counter() - started) * 1000
            try:
                reply = _parse(_content_of(payload))
            except ModelError as exc:
                last_error = exc
                if attempt < self._attempts:
                    LOG.emit(
                        "model",
                        f"判定输出不可用，重试一次（{_diagnose(payload)}）",
                        level="warn",
                        attempt=attempt,
                    )
                    continue
                raise ModelError(f"{exc}｜{_diagnose(payload)}") from exc

            usage = _usage_of(payload)
            LOG.emit(
                "model",
                f"模型回复 matched={reply.matched} 置信度 {reply.confidence:.2f} "
                f"（{elapsed_ms:.0f} ms，{usage}）：{reply.description}",
                matched=reply.matched,
                confidence=round(reply.confidence, 2),
                ms=round(elapsed_ms),
            )
            return reply

        raise last_error or ModelError("模型判定失败")

    def complete(self, system: str, user: str) -> str:
        """文本补全（自然语言转规则）。这条链路要输出很长的中文 prompt，
        用的上限比画面判定宽松得多，否则 JSON 会被截断。"""
        body = self._body(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            limit=self._draft_max_tokens,
        )
        return _content_of(self._post(body))

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                response = self._client.post(
                    f"{self._base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json=body,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < self._attempts:
                    LOG.emit(
                        "model",
                        f"模型调用第 {attempt} 次失败，重试（{exc}）",
                        level="warn",
                        attempt=attempt,
                    )
                    continue
                raise ModelError(f"模型调用失败：{exc}") from exc

            if response.status_code >= 400:
                raise ModelError(f"模型服务返回 HTTP {response.status_code}")

            try:
                payload = response.json()
            except ValueError as exc:
                raise ModelError(f"模型响应不是 JSON：{exc}") from exc
            if not isinstance(payload, dict):
                raise ModelError("模型响应不是对象")
            return payload

        raise ModelError(f"模型调用失败：{last_error}")


def _content_of(payload: dict[str, Any]) -> str:
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError(f"模型响应结构异常：{exc}") from exc
    if not isinstance(content, str):
        raise ModelError("模型响应的 content 不是字符串")
    return content


def _usage_of(payload: dict[str, Any]) -> str:
    """把 token 明细压成一行，便于日志里看耗时构成。"""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return "tokens=?"
    total = usage.get("completion_tokens")
    details = usage.get("completion_tokens_details")
    reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
    prompt_tokens = usage.get("prompt_tokens")
    parts = [f"prompt={prompt_tokens}", f"out={total}"]
    if isinstance(reasoning, int) and reasoning > 0:
        parts.append(f"推理={reasoning}")
    return "tokens(" + ",".join(parts) + ")"


def _diagnose(payload: dict[str, Any]) -> str:
    """输出不可用时给一句可诊断的话：是不是被截断了、token 花在哪。"""
    choice = (payload.get("choices") or [{}])[0]
    finish = choice.get("finish_reason") if isinstance(choice, dict) else None
    message = choice.get("message") if isinstance(choice, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    length = len(content) if isinstance(content, str) else 0
    parts = [f"finish={finish}", f"content_len={length}", _usage_of(payload)]
    if finish == "length":
        parts.append("输出被 max_tokens 截断，调大 model_max_tokens")
    elif length == 0:
        parts.append("模型返回空内容")
    return "，".join(parts)
