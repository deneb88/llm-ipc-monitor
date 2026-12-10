"""规则生成器的语言约束 —— 回归测试。

开放词表检测器（YOLO-World）的文本编码器是英文训练的，
具象监测的 prompt 必须是英文名词短语，否则实测 0 命中。
"""

from __future__ import annotations

import json

from llm_ipc_monitor.nl import RuleDrafter


class ScriptedClient:
    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.system = ""

    def complete(self, system: str, user: str) -> str:
        self.system = system
        return self._reply


def supported_reply() -> str:
    return json.dumps(
        {
            "supported": True,
            "rule": {"name": "黑猫", "prompt": "a black cat"},
        },
        ensure_ascii=False,
    )


class Test具象监测用英文查询:
    def test_提示词要求英文(self) -> None:
        client = ScriptedClient(supported_reply())
        RuleDrafter(client, kind="object").draft("监测一只黑色的猫")
        assert "英文" in client.system
        assert "a black cat" in client.system

    def test_提示词说明原因(self) -> None:
        client = ScriptedClient(supported_reply())
        RuleDrafter(client, kind="object").draft("监测一只黑色的猫")
        assert "YOLO-World" in client.system or "开放词表" in client.system

    def test_任务名仍要求中文(self) -> None:
        client = ScriptedClient(supported_reply())
        RuleDrafter(client, kind="object").draft("监测一只黑色的猫")
        assert "name 仍然用中文" in client.system


class Test语义判断用中文:
    def test_情形描述用中文(self) -> None:
        client = ScriptedClient(supported_reply())
        RuleDrafter(client, kind="situation").draft("婴儿是否有危险姿势")
        assert "中文" in client.system

    def test_框查询词要求英文(self) -> None:
        """box_query 是给开放词表检测器用的，必须英文；情形描述本身仍是中文。"""
        client = ScriptedClient(supported_reply())
        RuleDrafter(client, kind="situation").draft("婴儿是否有危险姿势")
        assert "box_query" in client.system
        assert "英文" in client.system


class Test两种类型互不串味:
    def test_具象与语义的附加提示不同(self) -> None:
        object_client = ScriptedClient(supported_reply())
        situation_client = ScriptedClient(supported_reply())
        RuleDrafter(object_client, kind="object").draft("x")
        RuleDrafter(situation_client, kind="situation").draft("x")
        assert object_client.system != situation_client.system

    def test_基础约束两种类型都保留(self) -> None:
        for kind in ("object", "situation"):
            client = ScriptedClient(supported_reply())
            RuleDrafter(client, kind=kind).draft("x")  # type: ignore[arg-type]
            assert "区域" in client.system
            assert "时段" in client.system
