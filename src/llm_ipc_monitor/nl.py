"""自然语言 → 规则。

监测类型（具象监测 / 语义判断）由使用者用开关显式选择，这里不做自动分支路由。
需求表达不了时明确拒答并给出最接近的方案，**绝不硬编一条错的规则**。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from llm_ipc_monitor.adapters import TextModelClient
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.rules import Rule

__all__ = ["Draft", "RuleDrafter"]

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)

SYSTEM_PROMPT = """你把使用者的监测需求转成一条监测规则。只输出一个 JSON 对象，不要输出其他内容。

规则可用的维度只有这些：
- name：任务名（中文，短）
- prompt：给检测器或模型的查询描述
- min_confidence：置信度门槛，0 到 1
- dwell_seconds：目标需连续存在多少秒才算命中
- cooldown_seconds：同一目标多少秒内不重复提醒

**不支持**的维度：区域划定（画面某一块）、时段（每天固定时间窗）、多目标组合、
跨摄像头、声音。任何依赖这些维度的需求都必须拒答。

能表达时输出：
{"supported": true, "rule": {"name": "...", "prompt": "...", "min_confidence": 0.5,
 "dwell_seconds": 0.0, "cooldown_seconds": 300.0}}

不能表达时输出：
{"supported": false, "reason": "为什么做不到（中文，一句话）",
 "alternatives": ["能做的最接近方案一", "方案二"]}

不要猜测、不要编造近似规则。宁可拒答。"""

OBJECT_HINT = """
本次是**具象监测**，prompt 会被送进开放词表检测器（YOLO-World）。
该检测器的文本编码器是英文训练的，**prompt 必须写成英文名词短语**，
例如 "a black cat"、"a potted plant"、"a person"。
name 仍然用中文。"""

SITUATION_HINT = """
本次是**语义判断**，prompt 会被送给模型看多帧画面，用中文写清楚要判断的情形。

另外请填 box_query：一个英文名词短语，指明这个情形里**最该被框出来的主体**
（例如 "a person"、"a baby"、"a cat"）。它只用于在通知截图上画框，
画不出来不影响判定。若情形里没有明确主体，填空字符串。"""


@dataclass(frozen=True, slots=True)
class Draft:
    rule: Rule | None
    rejection_reason: str | None = None
    alternatives: list[str] = field(default_factory=list)

    @property
    def supported(self) -> bool:
        return self.rule is not None


class RuleDrafter:
    def __init__(
        self,
        client: TextModelClient,
        kind: Literal["object", "situation"],
        default_cooldown_seconds: float = 300.0,
    ) -> None:
        self._client = client
        self._kind = kind
        self._default_cooldown = default_cooldown_seconds

    def draft(self, description: str) -> Draft:
        hint = OBJECT_HINT if self._kind == "object" else SITUATION_HINT
        raw = self._client.complete(SYSTEM_PROMPT + hint, description)
        payload = _load(raw)
        if not payload.get("supported"):
            reason = payload.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ModelError("模型拒答但没有给出原因")
            alternatives = payload.get("alternatives")
            return Draft(
                rule=None,
                rejection_reason=reason,
                alternatives=[item for item in alternatives if isinstance(item, str)]
                if isinstance(alternatives, list)
                else [],
            )

        rule_payload = payload.get("rule")
        if not isinstance(rule_payload, dict):
            raise ModelError("模型返回的 rule 不是对象")
        # 模型没给冷却时用配置值兜底；给了则以模型为准（规则维度优先）。
        rule_payload = dict(rule_payload)
        rule_payload.setdefault("cooldown_seconds", self._default_cooldown)
        try:
            rule = Rule(kind=self._kind, **rule_payload)
        except (ValidationError, TypeError) as exc:
            raise ModelError(f"模型生成的规则不合法：{exc}") from exc
        return Draft(rule=rule)


def _load(content: str) -> dict[str, Any]:
    text = _FENCE.sub("", content).strip()
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelError(f"模型返回的内容无法解析为 JSON：{text[:200]}") from exc
    if not isinstance(payload, dict):
        raise ModelError("模型返回的 JSON 不是对象")
    return payload
